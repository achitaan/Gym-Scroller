# Third-party notices

Second Attempt uses the works below. Full texts: [Apache-2.0](docs/licences/Apache-2.0.txt),
[OFL-1.1](docs/licences/OFL-1.1.txt), and [MIT, BSD-3-Clause](#licence-texts) at the end of this page.

Versions are the ones installed when this was checked on 25 December 2026. `web/package-lock.json` pins the web packages. The
Python packages are not pinned, so check them again when you build a release.

## Models

| Model | Source | Licence | Changed by us |
|---|---|---|---|
| MediaPipe Pose Landmarker, full, float16 | [Google](https://ai.google.dev/edge/mediapipe/solutions/vision/pose_landmarker) | Apache-2.0 | No |
| Barbell near-plate detector (RF-DETR Medium), `plate_320.onnx` and `plate_retry_576.onnx` | [ds-hub-sochi/barbell-near-plate-rfdetr](https://huggingface.co/ds-hub-sochi/barbell-near-plate-rfdetr), revision `10f03bf3c4283817742b230035939edd10c83948` | Apache-2.0, Copyright 2025 Roboflow, Inc. | No |
| `plate_576.int8.onnx`, served to the browser | made from `plate_retry_576.onnx` | Apache-2.0 | **Yes, see below** |

### Notice of modification

`plate_576.int8.onnx` is a modified version of `plate_retry_576.onnx` from the model above. Second Attempt changed it in
December 2026 with `scripts/quantise_plate.py`: the graph was simplified, and the weights of most matrix products were rounded
from 32-bit floating point to 8-bit integers. No training was done and no data was used. The file names its origin in its
`producer_name` field. It is distributed under Apache-2.0, without warranty. Its original authors did not make or endorse the
change.

## In the web app

| Package | Version | Licence | Copyright |
|---|---|---|---|
| react, react-dom | 19.3.1 | MIT | Meta Platforms, Inc. and affiliates |
| scheduler | 0.28.0 | MIT | Meta Platforms, Inc. and affiliates |
| three | 0.188.0 | MIT | 2010-2026 three.js authors |
| @mediapipe/tasks-vision | 1.5.0 | Apache-2.0 | Google. Its `NOTICE` file lists the libraries inside its WebAssembly runtime |
| onnxruntime-web, onnxruntime-common | 1.31.1 | MIT | Microsoft Corporation |
| Archivo, from @fontsource-variable/archivo | 5.3.1 | OFL-1.1 | 2020 The Archivo Project Authors (<https://github.com/Omnibus-Type/Archivo>) |

`onnxruntime-web` also installs these, which its WebAssembly build does not put in the web app: protobufjs and its
`@protobufjs/*` parts (BSD-3-Clause), flatbuffers and long (Apache-2.0), platform (MIT), guid-typescript (ISC), `@types/node` and
undici-types (MIT).

MediaPipe sends usage metrics to Google by default. The app blocks those requests (`web/src/vision/pose.ts`).

## On the server

Each package keeps its own licence file inside the Docker image, in its `*.dist-info` folder.

| Licence | Packages |
|---|---|
| MIT | aiosqlite, alembic, annotated-doc, annotated-types, anyio, fastapi, greenlet (parts PSF-2.0), attrs, h11, httptools, jsonschema, jsonschema-specifications, mako, mcp, mcp-types, pydantic, pydantic-core, pydantic-settings, PyJWT, PyYAML, referencing, rpds-py, SQLAlchemy, truststore, typing-inspection, uvloop (or Apache-2.0), watchfiles |
| MIT-0 | cffi |
| BSD-3-Clause | click, httpcore, httpcore2, httpx, httpx2, idna, MarkupSafe, pycparser, python-dotenv, scipy, sse-starlette, starlette, uvicorn, websockets |
| BSD-3-Clause and others (0BSD, MIT, Zlib, CC0-1.0) | numpy |
| Apache-2.0 | asyncpg, opentelemetry-api, python-multipart |
| Apache-2.0 or BSD-3-Clause | cryptography |
| MPL-2.0 | certifi (used unchanged) |
| PSF-2.0 | typing-extensions |

The numpy and scipy wheels contain OpenBLAS (BSD-3-Clause) and the GCC runtime libraries (GPL-3.0 with the runtime exception).

Only with the optional server tracker (`WITH_VISION=1`):

| Licence | Packages |
|---|---|
| Apache-2.0 | opencv-python-headless, flatbuffers |
| MIT | onnxruntime |
| BSD-3-Clause | protobuf |
| Apache-2.0 or BSD-2-Clause | packaging |

The OpenCV wheel contains FFmpeg (LGPL-2.1). Its `LICENSE-3RD-PARTY.txt` has the terms.

## Not shipped

These run only while building, testing or evaluating: TypeScript, Vite, Vitest, json-schema-to-typescript, Playwright, pytest, Ruff,
`onnx`, ffmpeg. The demo clip was drawn by `eval/render.py`; it contains no third-party footage.

## Licence texts

### MIT

Copyright (c) the holders named in the tables above.

```
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### BSD-3-Clause

```
Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are
met:

* Redistributions of source code must retain the above copyright
  notice, this list of conditions and the following disclaimer.
* Redistributions in binary form must reproduce the above copyright
  notice, this list of conditions and the following disclaimer in the
  documentation and/or other materials provided with the distribution.
* Neither the name of its author, nor the names of its contributors
  may be used to endorse or promote products derived from this software
  without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```
