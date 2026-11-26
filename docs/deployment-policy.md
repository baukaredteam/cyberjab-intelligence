# Deployment policy (CTI-13)

The deployment mode is a startup policy. Supported canonical values are
`workstation` and `server`. The existing `team`, `team_server`, and `headless`
aliases normalize to `server`; surrounding whitespace and case are normalized.
An absent setting defaults to workstation. An explicit invalid setting fails
startup rather than selecting workstation. Check existing configuration before
upgrading. Process environment takes precedence over `.env`.

Use the local launcher `--server` / `--workstation`, or configure `MANTIS_MODE`
locally and restart all workers. Explicit launcher flags override the inherited
mode. File-read and persistence failures stop the launch. A trusted local
configuration change can select either mode; workstation remains supported.

The mode API requires the application's current administrator identity. In team
server mode, the existing session resolver and global API guard remain in force.
Confirming the active mode returns the existing deployment summary without
writing configuration. A web transition away from server returns 400; a web
transition away from workstation returns 409 with local configuration/restart
instructions. No web request changes the process or saved startup mode. This
avoids inconsistent authorization between workers. The frontend displays the
server's error message and retains its current mode on failure.

Local configuration writes validate first, serialize writers with an OS file
lock, preserve unrelated settings, replace `.env` atomically, and only then
update the local process environment. Read/write errors propagate. A successful
write is not a claim of power-loss durability on every filesystem. Existing
file permissions are retained; operators remain responsible for host access.

Run focused tests from the repository root:

```
python backend/test_deployment_policy.py -v
```

These tests use synthetic identity dependencies at the router boundary and
disposable files/processes. They do not replace full application authentication,
browser, Windows/Linux launcher, or multiworker verification. Customer isolation,
model egress and other CTI-13 findings remain outside this change.
