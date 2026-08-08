FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl unzip openssh-client jq git && rm -rf /var/lib/apt/lists/*

ARG TERRAFORM_VERSION=1.9.8
RUN ARCH=$(dpkg --print-architecture) && \
    curl -fsSL "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_linux_${ARCH}.zip" -o tf.zip && \
    unzip tf.zip -d /usr/local/bin && rm tf.zip

RUN pip install --no-cache-dir uv

COPY workshop/requirements.txt /app/workshop/requirements.txt
RUN pip install --no-cache-dir -r /app/workshop/requirements.txt

RUN pip install --no-cache-dir git+https://github.com/ElDull/oci-cli.git@instance-principal-from-files

RUN git clone https://github.com/ElDull/pOliCI.git /opt/pOliCI && \
    cd /opt/pOliCI && uv sync

COPY . /app
WORKDIR /app
RUN chmod +x /app/entrypoint.sh /app/setup.sh && \
    install -m 755 /app/polici /usr/local/bin/polici && \
    echo 'PS1="\[\033[1;32m\]ociguana\[\033[0m\]:\[\033[1;34m\]\w\[\033[0m\]\$ "' >> /root/.bashrc && \
    echo 'source /app/motd.sh' >> /root/.bashrc

EXPOSE 9000

ENV OCIGUANA_LOCAL=1

ENTRYPOINT ["/app/entrypoint.sh"]
