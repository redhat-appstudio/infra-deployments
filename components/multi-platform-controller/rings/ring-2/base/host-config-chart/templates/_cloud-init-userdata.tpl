{{- define "multi-platform-controller.cloud-init-userdata" -}}
Content-Type: multipart/mixed; boundary="//"
MIME-Version: 1.0

--//
Content-Type: text/cloud-config; charset="us-ascii"
MIME-Version: 1.0
Content-Transfer-Encoding: 7bit
Content-Disposition: attachment; filename="cloud-config.txt"

#cloud-config
cloud_final_modules:
  - [scripts-user, always]
bootcmd:
  # MPC treats the host as ready when TCP :22 answers. Hold sshd down until
  # scripts-user (the init script) unmasks it. Mask both the service and
  # socket so socket activation cannot keep port 22 open. The socket unit
  # is absent on some AMIs.
  - systemctl mask --now sshd.service
  - systemctl mask --now sshd.socket || true
  - systemctl stop sshd.service
  - systemctl stop sshd.socket || true

--//
Content-Type: text/x-shellscript; charset="us-ascii"
MIME-Version: 1.0
Content-Transfer-Encoding: 7bit
Content-Disposition: attachment; filename="userdata.txt"

{{ . }}
--//--
{{- end -}}
