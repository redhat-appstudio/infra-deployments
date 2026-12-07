#!/bin/bash -ex

# --- cockpit SELinux policy for osbuild -------------------------------------
# The stock RHEL Cloud Access AMIs ship no cockpit-ws-selinux, so the host
# policy has no cockpit_ws_exec_t. osbuild labels the built tree with the
# tree's file_contexts and setfiles rejects any type the host policy does not
# define ("Invalid argument"), for root and non-root alike and in permissive
# mode too. The RHEL cloud image tree does include cockpit-ws-selinux, so the
# type has to exist on the host. See KONFLUX-12709.
install_cockpit_selinux() {
    local attempt
    for attempt in 1 2; do
        # Bound each attempt: a stalled repo or a held package-manager lock
        # must not eat MPC's allocation timeout before SSH is set up.
        if timeout 240 dnf -y install cockpit-ws-selinux; then
            break
        fi
        sleep 10
    done
    # A successful transaction is not proof the module loaded, rpm scriptlets
    # can fail. Check for the type the build actually needs, and stay
    # non-fatal either way so provisioning still completes.
    if ! grep -q cockpit_ws_exec_t \
        /etc/selinux/targeted/contexts/files/file_contexts; then
        echo "WARNING: cockpit_ws_exec_t missing, setfiles may fail" >&2
    fi
}
install_cockpit_selinux
# ----------------------------------------------------------------------------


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
