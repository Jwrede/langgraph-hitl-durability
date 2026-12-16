crash probability per site 0.0, deployment restart yes; 3 seeds x 36 mails, sums over all seeds

| variant | cases exactly right | duplicate orders | missing orders | duplicate approval requests | duplicate customer replies | missing replies | LLM calls | crashes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| pilot | 60/108 | 2 | 0 | 59 | 1 | 0 | 117 | 0 |
| pg-exit | 106/108 | 2 | 0 | 0 | 1 | 0 | 108 | 0 |
| pg-async | 106/108 | 1 | 0 | 1 | 0 | 0 | 109 | 0 |
| pg-sync | 107/108 | 0 | 0 | 0 | 1 | 0 | 108 | 0 |
| pg-sync-inline | 60/108 | 0 | 0 | 50 | 0 | 0 | 108 | 0 |
| hardened | 108/108 | 0 | 0 | 0 | 0 | 0 | 108 | 0 |

crash probability per site 0.1, deployment restart yes; 3 seeds x 36 mails, sums over all seeds

| variant | cases exactly right | duplicate orders | missing orders | duplicate approval requests | duplicate customer replies | missing replies | LLM calls | crashes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| pilot | 49/108 | 30 | 0 | 138 | 13 | 0 | 206 | 85 |
| pg-exit | 78/108 | 30 | 0 | 4 | 13 | 0 | 146 | 85 |
| pg-async | 78/108 | 15 | 0 | 9 | 13 | 0 | 128 | 85 |
| pg-sync | 83/108 | 11 | 0 | 4 | 13 | 0 | 115 | 85 |
| pg-sync-inline | 52/108 | 11 | 0 | 52 | 13 | 0 | 115 | 85 |
| hardened | 108/108 | 0 | 0 | 0 | 0 | 0 | 115 | 85 |
