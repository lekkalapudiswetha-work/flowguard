# FlowGuard benchmark

| Strategy | Healthy pass / executed | Coverage | Initial validity | Final validity | Recall | Precision | Generation (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| endpoint_random | 42/42 | 17.4% | 35.0% | 35.0% | 11.1% | 100.0% | 0.0015 |
| dependency_rules | 120/120 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 0.0116 |

Sequential and parallel seconds below sum the per-fixture medians.
- dependency_rules: 3.5932 sequential, 0.6734 parallel.
