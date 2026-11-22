# Phase 1 & 2 Benchmark Results

**Date**: 2026-10-21 07:28:57 UTC

## Hardware Environment
- **OS**: Windows 10
- **Architecture**: AMD64
- **Processor**: Intel64 Family 6 Model 186 Stepping 3, GenuineIntel
- **Python Version**: 3.11.5
- **Available Free RAM**: 4386.76 MB

## 1. Fast-Path Deterministic Parser Benchmark (Parser Only)
- **Iterations (N)**: 1500
- **Free RAM Before / After**: `4386.76 MB` / `4386.75 MB`
- **p50 Latency**: `0.0033 ms`
- **p95 Latency**: `0.0142 ms` (Target: < 50.0 ms)
- **p99 Latency**: `0.0176 ms`
- **Mean Latency**: `0.007 ms`
- **Min / Max**: `0.0012 ms` / `0.7025 ms`
- **Status**: **PASSED**

## 2. End-to-End ToolRouter Benchmark (Utterance to Tool Result)
- **Iterations (N)**: 1000
- **Free RAM Before / After**: `4384.32 MB` / `4393.66 MB`
- **p50 Latency**: `0.1425 ms`
- **p95 Latency**: `1.1592 ms` (Target: < 50.0 ms)
- **p99 Latency**: `1.2559 ms`
- **Mean Latency**: `0.3407 ms`
- **Min / Max**: `0.007 ms` / `3.7642 ms`
- **Status**: **PASSED**

## 3. Structured Intent Parser Pipeline Engine
- **Runs (N)**: 25
- **p50 Latency**: `0.0398 ms`
- **p95 Latency**: `0.0722 ms`
- **Mean Latency**: `0.0501 ms`
- **Status**: **measured**

### Live LLM Backends (Excluded per instructions)
- **Ollama (local 7B model)**: `not measured` - 7B model execution excluded per Phase 2 instructions to preserve host memory stability.
- **Gemini (cloud fallback)**: `not measured` - cloud_intent_parsing is false (default) in configuration.
