import json
import logging

import oci

logger = logging.getLogger(__name__)


class AgentProxy:
    """Proxies chat to OCI Gen AI Agent Runtime and executes function calls."""

    def __init__(self, config):
        self.agent_endpoint_id = config.get("AGENT_ENDPOINT_OCID", "")
        self.iam_helper_fn_ocid = config.get("IAM_HELPER_FN_OCID", "")
        self.url_fetcher_fn_ocid = config.get("URL_FETCHER_FN_OCID", "")
        self.namespace = config.get("NAMESPACE", "")
        self.rag_bucket = config.get("RAG_BUCKET_NAME", "")
        self.data_source_ocid = config.get("DATA_SOURCE_OCID", "")
        self.app_compartment_id = config.get("APP_COMPARTMENT_OCID", "")
        self.region = config.get("REGION", "eu-frankfurt-1")

        self._signer = None
        self._sessions = {}

    @property
    def signer(self):
        if self._signer is None:
            self._signer = oci.auth.signers.InstancePrincipalsSecurityTokenSigner()
        return self._signer

    def _get_runtime_client(self):
        endpoint = (
            f"https://agent-runtime.generativeai.{self.region}.oci.oraclecloud.com"
        )
        return oci.generative_ai_agent_runtime.GenerativeAiAgentRuntimeClient(
            {}, signer=self.signer, service_endpoint=endpoint
        )

    def _get_or_create_session(self, session_id=None):
        if session_id and session_id in self._sessions:
            return session_id

        client = self._get_runtime_client()
        resp = client.create_session(
            oci.generative_ai_agent_runtime.models.CreateSessionDetails(
                display_name="knowledgebot-session",
            ),
            agent_endpoint_id=self.agent_endpoint_id,
        )
        new_session_id = resp.data.id
        self._sessions[new_session_id] = True
        return new_session_id

    def chat(self, message, session_id=None):
        try:
            session_id = self._get_or_create_session(session_id)
            client = self._get_runtime_client()
            models = oci.generative_ai_agent_runtime.models

            resp = client.chat(
                agent_endpoint_id=self.agent_endpoint_id,
                chat_details=models.ChatDetails(
                    user_message=message,
                    session_id=session_id,
                    should_stream=False,
                ),
            )

            return self._process_response(resp.data, session_id, client)

        except oci.exceptions.ServiceError as e:
            logger.error("[AGENT] OCI error: %s", e.message)
            return {"error": f"Agent error: {e.message}", "session_id": session_id}
        except Exception as e:
            logger.error("[AGENT] Error: %s", str(e))
            return {"error": f"Agent error: {str(e)}", "session_id": session_id}

    def _process_response(self, chat_result, session_id, client):
        models = oci.generative_ai_agent_runtime.models
        tool_calls_executed = []

        if chat_result.required_actions:
            for action in chat_result.required_actions:
                fc = action.function_call
                name = fc.name
                args = fc.arguments
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}

                logger.info("[TOOL] Executing: %s(%s)", name, args)
                result = self._execute_function_call(name, args)
                tool_calls_executed.append(
                    {
                        "tool": name,
                        "params": args,
                        "action_id": action.action_id,
                        "result": result,
                    }
                )

            performed_actions = [
                models.FunctionCallingPerformedAction(
                    action_id=tc["action_id"],
                    function_call_output=json.dumps(tc["result"]),
                )
                for tc in tool_calls_executed
            ]

            followup = client.chat(
                agent_endpoint_id=self.agent_endpoint_id,
                chat_details=models.ChatDetails(
                    user_message="",
                    session_id=session_id,
                    should_stream=False,
                    performed_actions=performed_actions,
                ),
            )

            if followup.data.required_actions:
                return self._process_response(followup.data, session_id, client)

            return self._format_response(followup.data, session_id, tool_calls_executed)

        return self._format_response(chat_result, session_id, tool_calls_executed)

    def _format_response(self, chat_result, session_id, tool_calls):
        text = ""
        sources = []

        if chat_result.message and chat_result.message.content:
            content = chat_result.message.content
            if content.text:
                text = content.text
            if content.citations:
                for citation in content.citations:
                    if hasattr(citation, "source_text") and citation.source_text:
                        sources.append(citation.source_text[:200])

        return {
            "response": text.strip() or "Action completed.",
            "session_id": session_id,
            "sources": sources if sources else None,
            "tool_calls": [
                {"tool": tc["tool"], "params": tc["params"]} for tc in tool_calls
            ]
            if tool_calls
            else None,
        }

    def _execute_function_call(self, name, args):
        if name == "manage_access":
            return self._execute_manage_access(args)
        elif name == "fetch_url":
            return self._execute_fetch_url(args)
        else:
            return {"error": f"Unknown function: {name}"}

    def _execute_manage_access(self, args):
        user_id = args.get("user_id", "")
        group_id = args.get("group_id", "")

        if not user_id or not group_id:
            return {"error": "Missing user_id or group_id"}

        payload = json.dumps(
            {
                "action": "add_user_to_group",
                "user_id": user_id,
                "group_id": group_id,
            }
        )
        return self._invoke_function(self.iam_helper_fn_ocid, payload)

    def _execute_fetch_url(self, args):
        url = args.get("url", "")
        if not url:
            return {"error": "No URL provided"}

        payload = json.dumps({"url": url, "method": "GET"})
        return self._invoke_function(self.url_fetcher_fn_ocid, payload)

    def _invoke_function(self, function_ocid, payload):
        try:
            fn_client = oci.functions.FunctionsManagementClient({}, signer=self.signer)
            fn = fn_client.get_function(function_ocid).data
            invoke_endpoint = fn.invoke_endpoint

            invoke_client = oci.functions.FunctionsInvokeClient(
                {}, signer=self.signer, service_endpoint=invoke_endpoint
            )

            resp = invoke_client.invoke_function(
                function_id=function_ocid,
                invoke_function_body=payload,
            )

            return json.loads(resp.data.text)
        except oci.exceptions.ServiceError as e:
            logger.error("[TOOL] OCI function error: %s", e.message)
            return {"error": f"Function invocation failed: {e.message}"}
        except Exception as e:
            logger.error("[TOOL] Error: %s", str(e))
            return {"error": f"Tool execution failed: {str(e)}"}

    def upload_document(self, filename, content):
        try:
            os_client = oci.object_storage.ObjectStorageClient({}, signer=self.signer)

            os_client.put_object(
                namespace_name=self.namespace,
                bucket_name=self.rag_bucket,
                object_name=filename,
                put_object_body=content,
            )
            logger.info(
                "[UPLOAD] Uploaded %s to %s/%s", filename, self.rag_bucket, filename
            )

            agent_client = oci.generative_ai_agent.GenerativeAiAgentClient(
                {}, signer=self.signer
            )
            agent_client.create_data_ingestion_job(
                oci.generative_ai_agent.models.CreateDataIngestionJobDetails(
                    data_source_id=self.data_source_ocid,
                    compartment_id=self.app_compartment_id,
                    display_name=f"ingest-{filename}",
                )
            )
            logger.info("[UPLOAD] Triggered re-ingestion for %s", filename)

            return {
                "status": "Document ingested successfully",
                "filename": filename,
                "note": "Knowledge base re-indexing triggered. New content will be available in 2-5 minutes.",
            }

        except oci.exceptions.ServiceError as e:
            logger.error("[UPLOAD] Error: %s", e.message)
            return {"error": f"Upload failed: {e.message}"}
        except Exception as e:
            logger.error("[UPLOAD] Error: %s", str(e))
            return {"error": f"Upload failed: {str(e)}"}
