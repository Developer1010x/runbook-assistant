# Results

Written by `runbook-assistant eval --report` from the JSON files in this directory.

## Held-out split

149 cases (113 answerable, 36 unanswerable), 4235 sections in the index. Run on 2026-12-22; held-out runs so far: 1.

### Retrieval (answerable cases)

| mode | recall@1 | recall@3 | recall@5 | recall@10 | MRR@10 (95% CI) | nDCG@10 | MRR@10 minus bm25_raw (95% CI) | p50 ms |
|---|---|---|---|---|---|---|---|---|
| bm25_raw | 0.823 | 0.894 | 0.938 | 0.974 | 0.873 (0.818 to 0.921) | 0.731 | +0.000 (+0.000 to +0.000) | 2.6 |
| bm25 | 0.805 | 0.903 | 0.938 | 0.974 | 0.859 (0.803 to 0.909) | 0.698 | -0.013 (-0.041 to +0.013) | 2.6 |
| dense | 0.708 | 0.867 | 0.885 | 0.938 | 0.795 (0.733 to 0.857) | 0.639 | -0.077 (-0.136 to -0.025) | 20.4 |
| hybrid | 0.770 | 0.920 | 0.956 | 0.974 | 0.848 (0.792 to 0.898) | 0.713 | -0.024 (-0.066 to +0.016) | 25.6 |
| hybrid_rerank | 0.850 | 0.938 | 0.956 | 0.974 | 0.899 (0.851 to 0.942) | 0.722 | +0.027 (-0.019 to +0.073) | 1181.2 |

Recall@5 / MRR@10 by kind of case:

| mode | gitlab-rules/described | gitlab-rules/named | kube-prometheus/described | kube-prometheus/named | model-question |
|---|---|---|---|---|---|
| bm25_raw | 0.833 / 0.801 (n=18) | 0.882 / 0.855 (n=17) | 0.952 / 0.867 (n=21) | 1.000 / 0.906 (n=27) | 0.967 / 0.900 (n=30) |
| bm25 | 0.889 / 0.812 (n=18) | 0.941 / 0.828 (n=17) | 0.905 / 0.844 (n=21) | 0.963 / 0.876 (n=27) | 0.967 / 0.900 (n=30) |
| dense | 0.889 / 0.803 (n=18) | 0.941 / 0.874 (n=17) | 0.857 / 0.767 (n=21) | 0.926 / 0.853 (n=27) | 0.833 / 0.714 (n=30) |
| hybrid | 0.944 / 0.866 (n=18) | 1.000 / 0.870 (n=17) | 0.952 / 0.794 (n=21) | 1.000 / 0.890 (n=27) | 0.900 / 0.826 (n=30) |
| hybrid_rerank | 0.889 / 0.854 (n=18) | 1.000 / 0.941 (n=17) | 0.952 / 0.905 (n=21) | 1.000 / 0.957 (n=27) | 0.933 / 0.847 (n=30) |

### Answers and refusals (refusal threshold 1.51)

| metric | extractive (hybrid_rerank) | llama3.2:3b (hybrid_rerank) |
|---|---|---|
| cases | 149 | 149 |
| unanswerable cases | 36 | 36 |
| refusal precision | 0.9722 | 0.6364 |
| refusal recall | 0.9722 | 0.9722 |
| answerable cases answered with a gold citation | 0.8938 | 0.6637 |
| citation precision (cited sections that are gold) | 0.5062 | 0.6166 |
| citations inside the retrieved set | 1.0 | 1.0 |
| groundedness proxy (mean word support of kept steps) | 0.9762 | 0.7682 |
| steps written by the generator | 655 | 638 |
| steps dropped by the check | 7 | 322 |
| of those, dropped because a command was not in the cited section | 0 | 195 |
| citations outside the retrieved set, removed | 0 | 7 |
| model calls that failed over to extractive | 0 | 0 |
| p50 seconds per answer | 0.0 | 12.67 |

## Development split

149 cases (111 answerable, 38 unanswerable), 4235 sections in the index. Run on 2026-12-22; held-out runs so far: 1.

### Retrieval (answerable cases)

| mode | recall@1 | recall@3 | recall@5 | recall@10 | MRR@10 (95% CI) | nDCG@10 | MRR@10 minus bm25_raw (95% CI) | p50 ms |
|---|---|---|---|---|---|---|---|---|
| bm25_raw | 0.847 | 0.919 | 0.928 | 0.982 | 0.893 (0.839 to 0.941) | 0.753 | +0.000 (+0.000 to +0.000) | 5.0 |
| bm25 | 0.820 | 0.946 | 0.955 | 0.973 | 0.884 (0.837 to 0.930) | 0.727 | -0.008 (-0.040 to +0.024) | 4.5 |
| dense | 0.775 | 0.910 | 0.946 | 0.982 | 0.849 (0.792 to 0.902) | 0.701 | -0.043 (-0.094 to +0.009) | 31.3 |
| hybrid | 0.838 | 0.955 | 0.973 | 0.991 | 0.902 (0.857 to 0.944) | 0.775 | +0.009 (-0.024 to +0.044) | 30.7 |
| hybrid_rerank | 0.874 | 0.982 | 0.982 | 0.991 | 0.926 (0.886 to 0.961) | 0.786 | +0.033 (-0.014 to +0.086) | 927.4 |

Recall@5 / MRR@10 by kind of case:

| mode | gitlab-rules/described | gitlab-rules/named | kube-prometheus/described | kube-prometheus/named | model-question |
|---|---|---|---|---|---|
| bm25_raw | 0.857 / 0.867 (n=14) | 1.000 / 0.972 (n=18) | 0.880 / 0.821 (n=25) | 0.958 / 0.944 (n=24) | 0.933 / 0.876 (n=30) |
| bm25 | 0.929 / 0.845 (n=14) | 1.000 / 0.972 (n=18) | 0.920 / 0.850 (n=25) | 1.000 / 0.889 (n=24) | 0.933 / 0.876 (n=30) |
| dense | 0.929 / 0.848 (n=14) | 1.000 / 0.944 (n=18) | 0.880 / 0.765 (n=25) | 0.958 / 0.917 (n=24) | 0.967 / 0.809 (n=30) |
| hybrid | 0.929 / 0.905 (n=14) | 1.000 / 0.944 (n=18) | 0.920 / 0.818 (n=25) | 1.000 / 0.979 (n=24) | 1.000 / 0.883 (n=30) |
| hybrid_rerank | 1.000 / 0.917 (n=14) | 1.000 / 0.917 (n=18) | 0.920 / 0.884 (n=25) | 1.000 / 0.979 (n=24) | 1.000 / 0.928 (n=30) |

### Answers and refusals (refusal threshold 1.51)

| metric | extractive (hybrid_rerank) |
|---|---|
| cases | 149 |
| unanswerable cases | 38 |
| refusal precision | 0.9024 |
| refusal recall | 0.9737 |
| answerable cases answered with a gold citation | 0.9189 |
| citation precision (cited sections that are gold) | 0.5846 |
| citations inside the retrieved set | 1.0 |
| groundedness proxy (mean word support of kept steps) | 0.9746 |
| steps written by the generator | 621 |
| steps dropped by the check | 6 |
| of those, dropped because a command was not in the cited section | 0 |
| citations outside the retrieved set, removed | 0 |
| model calls that failed over to extractive | 0 |
| p50 seconds per answer | 0.0 |

## Tuning (development split only)

Refusal threshold on the top cross-encoder score: 1.51 (dev refusal precision 0.9024, recall 0.9737, F1 0.9367).
