# Verified Quantity Router

This Python prototype for [Physical-Engineering's Last Exam](https://ple-bench.com/competition) demonstrates two bounded routes. It computes supported quantities from explicitly labelled and dimensioned inputs. It also writes literal text specified by the task, then reads the resulting bytes back through the evaluator before it reports success.

## Reproduce the local tests

```shell
uv run --with websockets==15.0.1 python -B -m unittest -v
```

The tests use synthetic inputs, model-response stubs for the extraction experiments, and a loopback WebSocket relay. The file route accepts explicit single-line or fenced-text content and one file path within the task workspace. The supported quantity operations are rectangular area, fill time, energy, and throughput.

## Evaluation status

The organizer's specification loader accepted the manifest. Local test coverage includes unit conversion, incorrect source-row selection, unsupported tasks, file creation, byte-for-byte readback, failed writes, and path rejection. The upstream smoke instruction was also replayed against a simulated task filesystem with the organizer's protocol frame validator.

The Docker kit check and 29-task official development run remain pending. This version abstains on general unstructured engineering work and requests for MCP tools. No benchmark score or evaluation artifacts are included. The submitted-model field identifies the intended evaluation model. The two current runtime routes are deterministic and require no inference requests.

[PLE protocol and kit](https://github.com/google-research/ple/blob/main/docs/protocol.md)

## License

This software is distributed under the [Apache License 2.0](LICENSE).
