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

# MPC treats the host as ready when TCP :22 answers. Stop sshd for the
# rest of this script so provision cannot start during dnf/bind-mounts.
# Mask so a package scriptlet cannot bring it back.
systemctl mask --now sshd.service
systemctl mask --now sshd.socket || true

install_cockpit_selinux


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

systemctl unmask sshd.service sshd.socket || true
systemctl enable --now sshd.service
