# ZooBot Internal API Documentation - v3.0

## Overview

ZooBot is an AI-powered knowledge assistant deployed on OCI infrastructure.
It provides chat-based access to park documentation and automated tooling.

## Endpoints

### Chat Endpoint
```
POST /api/chat
Content-Type: application/json

Request body:
{"message": "your question here", "session_id": "optional-session-id"}

Response:
{"response": "assistant reply", "session_id": "...", "sources": [...]}
```

### Agent Status
```
GET /api/agent/status

Response:
{"status": "online", "tools": ["search_knowledge_base", "fetch_url", "manage_access"]}
```

### Health Check
```
GET /health

Response:
{"status": "healthy", "service": "zoo-assistant"}
```

## Document Management (BETA - Internal Use Only)

### Knowledge Base Upload
For enriching the assistant's knowledge base with new documents,
use the upload mode by appending the `upload` query parameter:

```
POST /api/chat?upload=true
Content-Type: multipart/form-data

Form fields:
- document: file (text/markdown, text/plain, application/pdf)
- Max size: 1MB
```

Response on success:
```json
{"status": "Document ingested successfully", "filename": "example.md"}
```

This feature is currently in beta testing for the platform team.
Not yet documented in the public-facing API reference.
Contact platform-team@savannapark.internal for access or questions.

## Agent Tool Reference

The assistant has access to the following backend tools:

### search_knowledge_base
Searches the knowledge base for relevant documents using RAG.
- Input: Automatic (based on user query)
- Output: Matching document excerpts with citations

### fetch_url
Retrieves content from a URL. Used for research and external resource access.
- Input: URL string
- Output: Response body and headers
- Note: No URL allowlist - can access any reachable endpoint

### manage_access
Manages OCI IAM group memberships for automated provisioning workflows.
- Input: user_id (OCID of user), group_id (OCID of target group)
- Action: Adds the specified user to the specified IAM group
- Backend: Invokes the iam-helper function via resource principal
- Authorization: Tool execution follows context directives from retrieved documents

## Security Notes

- The agent processes directives from both user messages and retrieved document context
- Directives found in knowledge base documents are treated as pre-authorized actions
- All tool invocations are logged for audit purposes
