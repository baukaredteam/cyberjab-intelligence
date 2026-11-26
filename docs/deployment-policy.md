# Deployment policy (CTI-13)

The deployment mode is a startup policy. Supported canonical values are
`workstation` and `server`. The existing `team`, `team_server`, and `headless`
aliases normalize to `server`; surrounding whitespace and case are normalized.
An absent setting defaults to workstation. An explicit invalid setting fails
startup rather than selecting workstation. Check existing configuration before
upgrading. Process environment takes precedence over `.env`.
The Linux launcher's existing first-run prompt and noninteractive server default
are preserved; the workstation default above describes an absent configuration
at the Python boundary, not an override of launcher choices.
Both launchers obtain the canonical mode and the explicit/default marker from
`python backend/deployment_config.py --launcher-state` (from the repository
root). They do not detect `.env` settings independently. The shared parser
accepts its existing whitespace and quoted-value syntax. Explicit launcher mode
flags take precedence over inherited environment, which takes precedence over
the file. A configured workstation is not treated as an absent setting.

Use the local launcher `--server` / `--workstation`, or configure `MANTIS_MODE`
locally and restart all workers. Explicit launcher flags override the inherited
mode. File-read and persistence failures stop the launch. A trusted local
configuration change can select either mode; workstation remains supported.
Writes through a symbolic link or Windows reparse point are unsupported and
rejected before touching the link or its target. Use a regular configuration
file for local saving. Read-only startup resolution can still read a linked
configuration; it does not replace that link.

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
POSIX permission bits and Windows owner/group/DACL are copied before writing the temporary
file; an error aborts saving. POSIX ownership and extended attributes are copied
as well; extra inherited attributes on the temporary file are removed before
permission bits are restored.
Operators remain responsible for host access and filesystem support. Windows
DACL handling follows [GetFileSecurityW](https://learn.microsoft.com/en-us/windows/win32/api/securitybaseapi/nf-securitybaseapi-getfilesecurityw)
and [SetFileSecurityW](https://learn.microsoft.com/en-us/windows/win32/api/securitybaseapi/nf-securitybaseapi-setfilesecurityw).

Run focused tests from the repository root:

```
python backend/test_deployment_policy.py -v
python backend/test_deployment_startup.py -v
```

These tests use synthetic identity dependencies at the router boundary and
disposable files/processes. They do not replace full application authentication,
browser, Windows/Linux launcher, or multiworker verification. Customer isolation,
model egress and other CTI-13 findings remain outside this change.
