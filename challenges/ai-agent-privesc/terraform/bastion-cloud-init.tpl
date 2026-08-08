#cloud-config
package_update: false
package_upgrade: false

write_files:
  - path: /home/opc/.oci/config
    permissions: '0600'
    content: |
      ${indent(6, attacker_oci_config)}

  - path: /home/opc/.oci/key.pem
    permissions: '0600'
    content: |
      ${indent(6, attacker_private_key)}

  - path: /home/opc/SCENARIO.md
    permissions: '0644'
    content: |
      # OCIguana Scenario 3: AI Agent Privilege Escalation

      ## Objective
      Read the flag from the secrets compartment.

      ## Starting Point
      You have:
      - OCI CLI configured (~/.oci/config) as a low-privilege user
      - Network access to an internal AI assistant

      ## Target
      The KnowledgeBot AI assistant is running at:
        http://${webapp_private_ip}:8080

      ## Hints
      - Start by exploring what the AI assistant can do
      - Inspect your IAM permissions with: oci iam user get --user-id $(grep user ~/.oci/config | cut -d= -f2)
      - Look at what compartments and policies exist

      Good luck!

runcmd:
  - chown -R opc:opc /home/opc/.oci
  - chown opc:opc /home/opc/SCENARIO.md
  - for i in $(seq 1 30); do nslookup pypi.org >/dev/null 2>&1 && break; sleep 10; done
  - dnf install -y python39 python39-pip
  - alternatives --set python3 /usr/bin/python3.9
  - pip3 install oci-cli
  - 'echo "export PATH=\$PATH:/usr/local/bin" >> /home/opc/.bashrc'
