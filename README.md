# Docker-Restic

Docker-Restic is a lightweight wrapper around Restic, specifically designed for container backups.

## Key Features

- **CLI**: Simple and intuitive command-line interface.
- **Profiles**: Flexible profile system for managing multiple Restic repositories.
- **Automation**: Built-in cron scheduling for recurring backup jobs.
- **Safety**: Automatic container management during backups via service labels.
- **Non-root**: Secure operation by running as a non-root user with minimal privileges.

## Getting Started

To get started with Docker-Restic, deploy the container using Docker or Docker Compose.
Replace `app-data` with an existing volume and create a `restic-password` file
readable by the container's `restic` user.

### Docker

```bash
docker run -d \
  --name docker-restic \
  --restart always \
  -v data:/var/lib/docker-restic \
  -v app-data:/backup/app-data:ro \
  -v "$(pwd)/restic-password:/run/secrets/default/restic-password:ro" \
  -v /etc/localtime:/etc/localtime:ro \
  -v /var/run/docker.sock:/var/run/docker.sock:ro \
  patrickap/docker-restic:latest
```

### Docker Compose

Alternatively, deploy Docker-Restic using Docker Compose:

```yaml
services:
  docker-restic:
    image: patrickap/docker-restic:latest
    restart: always
    # Optional: Add capabilities to read directories owned by other users
    # cap_add:
    #   - DAC_READ_SEARCH
    volumes:
      # Optional: Mount custom configuration files
      # - ./profiles.toml:/etc/docker-restic/profiles.toml:ro
      # - ./jobs.cron:/etc/docker-restic/jobs.cron:ro

      # Persist Restic data in a named volume
      - data:/var/lib/docker-restic

      # Files to back up
      - app-data:/backup/app-data:ro

      # Mount the password file for the default profile
      - ./restic-password:/run/secrets/default/restic-password:ro

      # Synchronize the container's local time with the host
      - /etc/localtime:/etc/localtime:ro

      # Mount the Docker socket for container management
      - /var/run/docker.sock:/var/run/docker.sock:ro

volumes:
  data:
  app-data:
    external: true
```

### Notes

- Bind mount Docker-Restic volumes to a dedicated location to ensure data persists across container recreations.
- The `DAC_READ_SEARCH` capability may be required when backing up volumes owned by different users or with restricted permissions. It allows Docker-Restic to read directories that would otherwise be inaccessible.
- For security and safety reasons, external volumes included in backups should be mounted as read-only using `:ro`.
- The default scheduled job uses container management and requires a Docker socket accessible to the `restic` user. If container management is not needed, provide a custom `jobs.cron`.
- For a Docker API proxy, set `DOCKER_HOST` to the proxy address and omit the socket mount from Docker-Restic. The proxy container may need `group_add` (or `--group-add`) with the socket's group ID. Restrict access to the proxy and its permitted API operations.
- For a direct Unix socket, set `GID` to the socket's group ID if that group grants access. Adding a supplementary group with `--group-add` or Compose `group_add` is not sufficient: the container's privilege drop resets supplementary groups.
- Changing `UID` or `GID` triggers recursive ownership changes in the data, configuration, and cache directories. Read-only paths could fail; ensure they are already readable.

## Configuration

Docker-Restic provides default configurations to simplify the initial setup. On startup, the container:

1. Checks and corrects potential permission issues.
2. Initializes a Restic repository for each configured profile if it does not already exist. Errors, such as a missing or unreadable password file, will prevent a container startup.
3. Starts the cron process to execute scheduled jobs.

The following configuration files are provided with default configurations:

| File | Location |
| --- | --- |
| `profiles.toml` | `/etc/docker-restic/profiles.toml` |
| `jobs.cron` | `/etc/docker-restic/jobs.cron` |

Custom configuration files can optionally be mounted into the container. After changing the configuration, restart the container to apply the changes.

### Environment Variables

The following environment variables can be set:

| Variable | Default | Description |
| --- | --- | --- |
| `UID` | `1234` | User ID of the `restic` user. |
| `GID` | `1234` | Group ID of the `restic` user. |
| `DOCKER_RESTIC_DATA_DIR` | `/var/lib/docker-restic` | Directory for application state and data. |
| `DOCKER_RESTIC_CONFIG_DIR` | `/etc/docker-restic` | Directory containing configuration files, such as `profiles.toml` and `jobs.cron`. |
| `DOCKER_RESTIC_CONTAINER_STOP_LABEL` | `docker-restic.container.stop=true` | Default label (with value) selecting containers to stop and start. |
| `DOCKER_RESTIC_CONTAINER_EXEC_LABEL` | `docker-restic.container.exec` | Default label whose value is executed in matching containers. |
| `RESTIC_CACHE_DIR` | `/var/cache/restic` | Directory used by Restic to store its cache. |

### Profiles

A profile defines how Restic is invoked for a specific repository. All profiles are configured in `profiles.toml`. All Restic-specific flags are supported. A `default` profile is preconfigured out of the box.

To pass specific environment variables to a Restic profile, use the `[default._meta]` section. Currently only `env-file` is supported. The setting is optional. When specified, the file is loaded every time `docker-restic exec` is run with the provided profile. A path that is missing or not a regular file is skipped with a warning. A file that cannot be read fails that profile.

In general, entries that are not intended to be processed by Restic and are reserved for internal use must start with `_`.

Example:

```toml
[default._meta]
env-file = "/run/secrets/default/.env"

[default]
repo = "${DOCKER_RESTIC_DATA_DIR}/default/repository"
password-file = "/run/secrets/default/restic-password"

[default.forget]
keep-daily = 7
...
```

The following rules apply to profile configuration:

- A top-level table (e.g. `[default]`) defines a profile. Its scalar values are passed as flags to every Restic command.
- Keys starting with `_` (e.g. `[default._meta]`) are ignored when processing command-line flags and arguments.
- Every other nested table (e.g. `[default.forget]`) defines additional flags that are appended to the corresponding Restic command.
- Arguments are matched consecutively against the configured paths. After the first unmatched argument, the remaining arguments are passed through without further matching.
- Values are converted to strings. Boolean `true` becomes `--flag` and `false` becomes `--flag false`.
- Environment variables referenced in the configuration file are automatically substituted.
- Any number of profiles can be configured. Each profile requires its own configuration. Names should not contain spaces or newlines.

### Scheduling

Backup jobs are defined in `jobs.cron` and executed automatically according to their cron schedules. By default, `/backup` is backed up to the `default` profile daily at `00:00`. Mount the intended data at `/backup`. The job runs `forget` only if the backup succeeds and `check` only if `forget` succeeds. The job exits with the exit code of the first failed command.

Mount a custom `jobs.cron` to schedule other profiles. Use multiple `-p` options to run a command for multiple profiles.

Example:

```cron
0 0 * * * docker-restic exec -p default -s backup /backup && docker-restic exec -p default forget && docker-restic exec -p default check
```

### Container Labels

Docker-Restic uses Docker labels to control container behavior during backups and execute commands inside containers.

The following labels are supported:

```yaml
labels:
  # Stop the container during a backup and restart it afterwards
  - docker-restic.container.stop=true

  # Execute a custom command inside the container during a backup
  - docker-restic.container.exec=<command>
```

### Master Keys

Additional master keys can be added to a Restic repository using:

```bash
docker-restic exec --profile <profile> key add
```

This allows you to grant repository access without sharing the primary key.

Make sure to execute this command as the intended user, as the resulting key will be owned by that user.

Each key provides the same level of access and can be revoked individually. Using separate keys also helps protect the primary key and reduces the risk of exposing it.

## CLI Reference

All Restic-related commands should be executed through the `docker-restic` CLI.

To list the available commands:

```bash
docker-restic --help
```

### Commands

| Command | Description |
| --- | --- |
| `docker-restic exec --profile <profile> <restic_args>` | Executes Restic using the configuration of specified profiles. |
| `docker-restic container exec [--label <label>]` | Executes commands from a label in matching running containers. |
| `docker-restic container stop [--label <label>]` | Stops matching running containers. |
| `docker-restic container start [--label <label>]` | Starts matching exited containers. |
| `docker-restic profile ls` | Lists all configured profiles, one per line. |
| `docker-restic profile get <path>` | Prints a configuration value at a dot-separated path, such as `default.repo` or `default.paths.0`. Strings are printed raw; other values are converted to JSON. Missing values print `null`. |

Use `--container-stop` or `--container-exec` with `docker-restic exec` to manage labeled containers.
After a stop is attempted, `--container-stop` starts all matching exited containers, including containers that were already stopped.
If the restart fails, the failure is logged. It is raised only when nothing else failed, so an earlier error (or an interrupt such as Ctrl+C) is never masked.
Restic command failures are reported per profile; other profiles still run. With a single profile the command exits with Restic's exit code, with multiple profiles it exits with `1` if any of them failed.

## Manual Backups and Dumps

For manual backups or other operations, connect to the Docker-Restic container using a shell:

```bash
docker exec -it <container_name> /bin/sh
```

You can then execute the available `docker-restic` commands directly.

## Restore from Backup

To restore a backup, create a Docker volume with the appropriate name and copy the restored data into it.

The following example demonstrates how to restore a backup:

```bash
# List all snapshots
docker-restic exec --profile <profile> snapshots

# Check the Restic repository
docker-restic exec --profile <profile> check --read-data

# Export the latest backup
docker-restic exec --profile <profile> dump latest / > backup.tar

# Extract the backup
tar -xvf backup.tar -C /tmp/backup

# Stop the containers
docker stop <container_name>

# Create a Docker volume
docker volume create <volume_name>

# Copy the restored data into the volume using a temporary container
docker run --rm -it \
  -v <volume_name>:/to \
  -v <path_to_backup>:/from \
  alpine /bin/sh -c 'cp -av /from/. /to'

# Restart the containers
docker restart <container_name>
```

## Contributing

To run Docker-Restic locally, you can either build and run the Docker image using the provided Dockerfile or use Docker Compose.

To publish a new release, run:

```bash
just release <patch|minor|major>
```

This command automatically increments the semantic version according to the specified release type.
