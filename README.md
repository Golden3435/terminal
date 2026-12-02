# Linux browser terminal

Run an interactive Linux shell in your browser. The server starts one disposable
Alpine Linux container and connects it to a terminal emulator through a PTY, so
shell commands, interactive programs, control keys, and terminal resizing work.

## Requirements

- Linux with Python 3 and Docker installed and running
- Permission to run Docker as the current user
- Node.js and npm (to install the browser terminal assets)
- Internet access for the initial npm install and Docker image download

## Start

```sh
npm ci
npm start
```

Open the complete URL printed by the server on the same machine. The first
startup may take a little longer while Docker downloads the Alpine image. Use
the terminal normally, for example `pwd`, `ls`, or `vi`. Press Ctrl+C in the
server's terminal to stop it and remove the container. Run `npm test` for the
automated server tests.

## Isolation and limitations

The server listens only on `127.0.0.1`, uses a random access token in the URL,
and checks the host and origin of API requests. Treat the full URL as a
password. This is a local, single-user tool, not a public or multi-user
service; do not expose it through a proxy or share the URL. Multiple tabs
using the URL share the same session and compete for output.

The shell runs as an unprivileged user in a Docker container with no network
access, no host mounts, a read-only root filesystem, a writable temporary
`/tmp`, dropped capabilities, and CPU, memory, process and temporary-storage
limits. Files created in `/tmp` disappear when the container exits. Network
access and package installation are intentionally unavailable. Docker
containers share the host kernel and are not a complete security boundary for
hostile workloads; keep Docker and the host up to date. If the server is
forcibly killed, its container may need to be removed manually with
`docker rm -f <container-name>`.
