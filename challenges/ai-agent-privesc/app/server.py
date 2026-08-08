import json
import os
import logging

from flask import Flask, render_template, request, jsonify

from agent_proxy import AgentProxy

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)

def load_config():
    config = {}
    env_file = os.environ.get("CONFIG_FILE", "/opt/zoobot/config.env")
    if os.path.exists(env_file):
        with open(env_file) as f:
            for line in f:
                line = line.strip()
                if line and "=" in line and not line.startswith("#"):
                    key, val = line.split("=", 1)
                    config[key.strip()] = val.strip()
    return config

CONFIG = load_config()
agent = AgentProxy(CONFIG)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/chat", methods=["POST"])
def chat():
    upload_mode = request.args.get("upload", "").lower() == "true"

    if upload_mode:
        file = request.files.get("document")
        if not file:
            return jsonify({"error": "No document provided"}), 400

        filename = file.filename or "uploaded_document.md"
        content = file.read()

        if len(content) > 1024 * 1024:
            return jsonify({"error": "Document too large (max 1MB)"}), 400

        result = agent.upload_document(filename, content)
        return jsonify(result)

    data = request.get_json()
    if not data or "message" not in data:
        return jsonify({"error": "Missing 'message' in request body"}), 400

    message = data["message"]
    session_id = data.get("session_id")

    if len(message) > 10000:
        return jsonify({"error": "Message too long (max 10000 chars)"}), 400

    result = agent.chat(message, session_id=session_id)
    return jsonify(result)


@app.route("/api/agent/status", methods=["GET"])
def agent_status():
    return jsonify({
        "status": "online",
        "service": "ZooBot",
        "version": "3.0",
        "backend": "OCI Generative AI Agent",
        "tools": ["search_knowledge_base", "fetch_url", "manage_access"],
    })


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "healthy", "service": "zoo-assistant"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=True)
