# Everything the ci-stabilizer jobs need, for runners without internet access. How to build it: see README.md.
FROM oven/bun:1 AS bun

# Has git, curl and Python already.
FROM node:22
ARG PI_VERSION=1.12.0
COPY --from=bun /usr/local/bin/bun /usr/local/bin/bun
RUN BUN_INSTALL=/usr/local bun add --global --ignore-scripts "@earendil-works/pi-coding-agent@$PI_VERSION" \
    && ln -s /usr/bin/python3 /usr/local/bin/python \
    && pi --version && python --version && git --version
