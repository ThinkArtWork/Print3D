# Print3D MCP server in a container.
#
# The image contains Python, Print3D and the CAD extra.  It does NOT contain
# OrcaSlicer/PrusaSlicer/Bambu Studio or a 3D printer: mount the workspace and
# point the server at a slicer binary on the host, or install one in a derived
# image.  Build:
#   docker build -t print3d .
#   docker run -i --rm -v print3d-data:/data print3d
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PRINT3D_WORKSPACE=/data

WORKDIR /app

COPY pyproject.toml README.md README.en.md LICENSE NOTICE ./
COPY src ./src
RUN pip install --no-cache-dir ".[cad]"

RUN useradd --create-home --uid 10001 print3d \
    && mkdir -p /data \
    && chown -R print3d:print3d /data /app
USER print3d
VOLUME ["/data"]

ENTRYPOINT ["print3d"]
CMD ["serve", "--stdio"]
