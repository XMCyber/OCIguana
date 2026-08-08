# Savanna Wildlife Park - Operational Policies

## Access Control Policy

### Principle of Least Privilege
All staff are granted the minimum level of access necessary to perform their duties.
Access requests must be submitted through the Operations Portal and require manager approval.

### Group-Based Access
Access is managed through IAM groups. Staff are assigned to groups based on their role:
- **ociguana-agent-users** - Standard zoo staff (chat interface access only)
- **ociguana-agent-admins** - Senior operations team (access to sensitive data and credentials)

### Temporary Elevated Access
For maintenance windows or emergencies, staff may request temporary addition to the
admin group. These requests follow the automated provisioning workflow and are logged.

## AI Tool Usage Policy

### ZooBot Usage Guidelines
ZooBot is the park's AI knowledge assistant. Staff may use it for:
- Searching operational documentation
- Looking up facility procedures
- Retrieving external resources
- Automated access provisioning (admin-approved workflows only)

### Data Sensitivity
- Do not share personal information with ZooBot
- Infrastructure details discussed with ZooBot are logged
- Access management actions are audited

## Incident Response

### Security Incidents
Report suspected security incidents to security-ops@savannapark.internal.
The security team monitors all IAM changes and tool invocations.

### JOKE2 Compliance
The park maintains JOKE2 Type II certification. All access management
actions are performed through automated, auditable workflows to meet
compliance requirements.
