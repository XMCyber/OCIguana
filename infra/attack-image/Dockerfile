FROM oraclelinux:8-slim

RUN microdnf install -y \
    python39 python39-pip \
    openssh-clients \
    sudo \
    curl jq git unzip tar \
    && microdnf clean all

# OCI CLI fork (instance-principal-from-files branch)
RUN pip3.9 install --no-cache-dir \
    git+https://github.com/ElDull/oci-cli.git@instance-principal-from-files

# pOliCI (uv sync runs later, as opc, so the venv interpreter is opc-accessible)
RUN pip3.9 install --no-cache-dir uv && \
    git clone https://github.com/ElDull/pOliCI.git /opt/pOliCI

# Make polici available on PATH
COPY polici /usr/local/bin/polici
RUN chmod +x /usr/local/bin/polici

# MOTD for when participants SSH in
COPY motd /etc/motd
RUN echo '[ -z "$MOTD_SHOWN" ] && cat /etc/motd && export MOTD_SHOWN=1' >> /etc/profile.d/motd.sh

# Default user matches OCI instance (opc)
RUN useradd -m -s /bin/bash opc && \
    mkdir -p /etc/sudoers.d && \
    echo 'opc ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/opc && \
    chmod 0440 /etc/sudoers.d/opc && \
    chown -R opc:opc /opt/pOliCI

USER opc
# As opc so .venv's interpreter lands under /home/opc (readable by opc); running
# it as root would put it in /root/.local/share/uv (0700) and `polici` (uv run)
# would fail with a permission error.
RUN cd /opt/pOliCI && uv sync
WORKDIR /home/opc
