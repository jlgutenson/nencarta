// Command nencarta-ecam calls go-consequences' ComputeEcam for each county.
// Build this file from the go-consequences module, as Dockerfile.prod does.
package main

import (
	"encoding/json"
	"fmt"
	"io"
	"math"
	"os"
	"regexp"
	"strconv"

	"github.com/USACE/go-consequences/indirecteconomics"
)

type countyRequest struct {
	ID         string  `json:"id"`
	StateFIPS  string  `json:"statefips"`
	CountyFIPS string  `json:"countyfips"`
	CLR        float64 `json:"clr"`
	LLR        float64 `json:"llr"`
}

type sectorImpact struct {
	Sector        string   `json:"sector"`
	Benchmark     float64  `json:"benchmark"`
	PostShock     float64  `json:"post_shock"`
	PercentChange *float64 `json:"percent_change"`
	Change        *float64 `json:"change"`
}

type countyResponse struct {
	countyRequest
	Status            string         `json:"status"`
	ECAMExitCode      *int           `json:"ecam_exit_code,omitempty"`
	Error             string         `json:"error,omitempty"`
	ProductionImpacts []sectorImpact `json:"production_impacts"`
	EmploymentImpacts []sectorImpact `json:"employment_impacts"`
}

type ecamCompute func(string, string, float64, float64) (indirecteconomics.EcamResult, error)

func computeCounty(request countyRequest, compute ecamCompute) (response countyResponse) {
	response = countyResponse{countyRequest: request, Status: "error",
		ProductionImpacts: []sectorImpact{}, EmploymentImpacts: []sectorImpact{}}
	// Keep an unexpected county failure explicit and continue the remaining counties.
	defer func() {
		if recovered := recover(); recovered != nil {
			response.Error = fmt.Sprintf("ECAM client panicked: %v", recovered)
		}
	}()
	if !regexp.MustCompile(`^[0-9]{2}$`).MatchString(request.StateFIPS) ||
		!regexp.MustCompile(`^[0-9]{3}$`).MatchString(request.CountyFIPS) {
		response.Error = "statefips and countyfips must be two and three digits"
		return
	}
	if math.IsNaN(request.CLR) || math.IsInf(request.CLR, 0) || request.CLR < 0 || request.CLR > 1 ||
		math.IsNaN(request.LLR) || math.IsInf(request.LLR, 0) || request.LLR < 0 || request.LLR > 1 {
		response.Error = "CLR and LLR must be finite loss fractions between zero and one"
		return
	}
	result, err := compute(request.StateFIPS, request.CountyFIPS, request.CLR, request.LLR)
	if err != nil {
		response.Error = err.Error()
		// ComputeEcam exposes a nonzero ECAM exit code in this library error.
		// Preserve the service failure and skip this county without retrying it.
		parts := regexp.MustCompile(`^ECAM server returned Error Code (-?[0-9]+)$`).FindStringSubmatch(err.Error())
		if len(parts) == 2 {
			if code, parseErr := strconv.Atoi(parts[1]); parseErr == nil && code != 0 {
				response.Status = "skipped"
				response.ECAMExitCode = &code
			}
		}
		return
	}
	response.Status = "success"
	exitCode := 0
	response.ECAMExitCode = &exitCode
	for _, row := range result.ProductionImpacts {
		response.ProductionImpacts = append(response.ProductionImpacts,
			sectorImpact{Sector: row.Sector, Benchmark: row.Benchmark, PostShock: row.PostShock,
				PercentChange: row.PercentChange, Change: row.Change})
	}
	for _, row := range result.EmploymentImpacts {
		response.EmploymentImpacts = append(response.EmploymentImpacts,
			sectorImpact{Sector: row.Sector, Benchmark: row.Benchmark, PostShock: row.PostShock,
				PercentChange: row.PercentChange, Change: row.Change})
	}
	return
}

func runBatch(input io.Reader, output io.Writer, compute ecamCompute) (bool, error) {
	var requests []countyRequest
	decoder := json.NewDecoder(input)
	if err := decoder.Decode(&requests); err != nil {
		return false, fmt.Errorf("read ECAM requests: %w", err)
	}
	if requests == nil {
		return false, fmt.Errorf("ECAM input must be a JSON array")
	}
	var extra interface{}
	if err := decoder.Decode(&extra); err != io.EOF {
		return false, fmt.Errorf("ECAM input must contain a single JSON array")
	}
	responses := make([]countyResponse, 0, len(requests))
	failed := false
	for _, request := range requests {
		response := computeCounty(request, compute)
		responses = append(responses, response)
		failed = failed || response.Status == "error"
		if response.Status == "skipped" {
			fmt.Fprintf(os.Stderr, "Skipping ECAM county %s%s: %s\n", request.StateFIPS, request.CountyFIPS, response.Error)
		}
	}
	encoder := json.NewEncoder(output)
	encoder.SetIndent("", "  ")
	if err := encoder.Encode(responses); err != nil {
		return failed, fmt.Errorf("write ECAM responses: %w", err)
	}
	return failed, nil
}

func run(args []string) error {
	if len(args) != 2 {
		return fmt.Errorf("usage: nencarta-ecam INPUT.json OUTPUT.json")
	}
	input, err := os.Open(args[0])
	if err != nil {
		return err
	}
	defer input.Close()
	output, err := os.Create(args[1])
	if err != nil {
		return err
	}
	defer output.Close()
	failed, err := runBatch(input, output, indirecteconomics.ComputeEcam)
	if err != nil {
		return err
	}
	if failed {
		return fmt.Errorf("one or more ECAM counties failed; see %s", args[1])
	}
	return nil
}

func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
