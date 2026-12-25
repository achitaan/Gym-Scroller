# Models

This folder is filled by `python scripts/fetch_models.py` and is not in version control.

| File | Used for | Size | Licence |
|---|---|---|---|
| `plate_retry_576.onnx` | finding the plate in the whole frame | 121 MB | Apache-2.0 |
| `plate_320.onnx` | measuring it in a crop | 119 MB | Apache-2.0 |

Source: [ds-hub-sochi/barbell-near-plate-rfdetr](https://huggingface.co/ds-hub-sochi/barbell-near-plate-rfdetr), revision
`10f03bf3c4283817742b230035939edd10c83948`. RF-DETR Medium fine-tuned by its authors on side views of weightlifting.
The checksums are pinned in the script. We use the weights as published and train nothing.

The download is redirected to `us.aws.cdn.hf.co`, so a network allowlist needs both that host and `huggingface.co`.

Without these files the app still works: tracking runs in the browser, and `POST /api/analyses/upload` answers 501.
