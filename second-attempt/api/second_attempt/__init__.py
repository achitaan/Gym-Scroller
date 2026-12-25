import os

# Our matrices are small. On a busy server, BLAS threads fight each other and turn milliseconds into minutes.
# This has to be set before numpy is first imported.
for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(name, "1")

__version__ = "0.1.0"
