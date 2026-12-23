#!/bin/bash -ex

# Variant of linux-root-amd64-nvme-init.sh used by stone-prod-p02 only (RHELCMP-15736).
# Fold back into linux-root-amd64-nvme-init.sh and delete this file once the change is
# promoted to every cluster that offers linux-root/*.

# The stock RHEL Cloud Access AMIs ship no cockpit-ws-selinux, so the host
# policy has no cockpit_ws_exec_t. osbuild labels the built tree with the
# tree's file_contexts and setfiles rejects any type the host policy does not
# define ("Invalid argument"), for root and non-root alike and in permissive
# mode too. The RHEL cloud image tree does include cockpit-ws-selinux.
install_cockpit_selinux() {
    # One bounded attempt: dnf retries downloads itself (--setopt=timeout
    # applies per connection), and a retry after a killed transaction would
    # only find the lock it left behind.
    timeout 300 dnf -y --setopt=timeout=60 install cockpit-ws-selinux ||
        true
    # A successful transaction is not proof the module loaded, rpm scriptlets
    # can fail. Check the type the build actually needs. Stay non-fatal so
    # provisioning completes, but also write the warning to the instance
    # console log: the build otherwise fails later with an opaque setfiles
    # error on a host that is already in use.
    if ! grep -q cockpit_ws_exec_t \
        /etc/selinux/targeted/contexts/files/file_contexts; then
        echo "WARNING: cockpit_ws_exec_t missing, setfiles will fail" >&2
        echo "mpc-provisioning: cockpit-ws-selinux missing (RHELCMP-15736)" \
            2>/dev/null > /dev/kmsg || true
    fi
}
install_cockpit_selinux

# cockpit-ws-selinux requires selinux-policy 38.1.86-1.el9, and that policy no
# longer defines insights_client_cache_t. RHEL 9.6 image trees still label
# /var/cache/insights* with it, so define the type locally. The file_type
# attribute is required: without it relabelto is denied. This is a no-op when
# the host policy still knows the type (install failed, policy not upgraded).
install_compat_selinux_type() {
    # A private probe in a root-only directory: /tmp is world-writable and a
    # planted symlink would make chcon relabel whatever it points at. Without a
    # probe there is no way to check the type, so leave the policy untouched
    # rather than risk a duplicate declaration.
    local probe cil dir
    for dir in /root /run /var/tmp; do
        probe=$(mktemp "$dir/.mpc-selinux-probe.XXXXXX" 2>/dev/null) && break
        probe=""
    done
    if [ -z "$probe" ]; then
        echo "WARNING: no probe file, SELinux policy left untouched" >&2
        echo "mpc-provisioning: no selinux probe file (RHELCMP-15736)" \
            2>/dev/null > /dev/kmsg || true
        return 0
    fi
    if chcon -t insights_client_cache_t "$probe" 2>/dev/null; then
        rm -f "$probe" || true
        return 0
    fi
    cil=/etc/selinux/mpc-compat.cil
    # Every step is guarded: under set -e an unguarded failure would abort the
    # script before the mounts and the ec2-user key, leaving the host unusable.
    if printf '(type insights_client_cache_t)\n' >"$cil" 2>/dev/null &&
        printf '(typeattributeset file_type (insights_client_cache_t))\n' >>"$cil" 2>/dev/null &&
        semodule -i "$cil"; then
        if chcon -t insights_client_cache_t "$probe" 2>/dev/null; then
            rm -f "$probe" || true
            return 0
        fi
    fi
    rm -f "$probe" || true
    echo "WARNING: insights_client_cache_t unavailable, setfiles will fail" >&2
    echo "mpc-provisioning: insights_client_cache_t unavailable (RHELCMP-15736)" \
        2>/dev/null > /dev/kmsg || true
}
install_compat_selinux_type


# Format and mount NVMe disk
mkfs -t xfs /dev/nvme1n1
mount /dev/nvme1n1 /home

# Create required directories
mkdir -p /home/var-lib-containers /var/lib/containers /home/var-tmp /var/tmp /home/ec2-user/.ssh

# Setup bind mounts
mount --bind /home/var-lib-containers /var/lib/containers
mount --bind /home/var-tmp /var/tmp
chmod 1777 /home/var-tmp /var/tmp
chown root:root /home/var-tmp /var/tmp
restorecon -r /var/lib/containers /var/tmp

# Configure ec2-user SSH access
chown -R ec2-user /home/ec2-user
sed -n 's,.*\(ssh-.*\s\),\1,p' /root/.ssh/authorized_keys > /home/ec2-user/.ssh/authorized_keys
chown ec2-user /home/ec2-user/.ssh/authorized_keys
chmod 600 /home/ec2-user/.ssh/authorized_keys
chmod 700 /home/ec2-user/.ssh
restorecon -r /home/ec2-user

systemctl unmask sshd.service
systemctl unmask sshd.socket || true
systemctl enable --now sshd.service
