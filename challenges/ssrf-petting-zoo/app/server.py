import requests
from flask import Flask, render_template, request, jsonify
import oci

app = Flask(__name__)

ANIMALS = {
    "gerald": {
        "name": "Gerald the Goat",
        "species": "goat",
        "personality": "A know-it-all philosopher goat who answers everything with dramatic flair.",
        "knowledge_url": "https://en.wikipedia.org/api/rest_v1/page/summary/{topic}",
        "emoji": "\U0001f410",
    },
    "professor_peck": {
        "name": "Professor Peck",
        "species": "chicken",
        "personality": "A scholarly chicken who clucks between words and cites obscure sources.",
        "knowledge_url": "https://en.wikipedia.org/api/rest_v1/page/summary/{topic}",
        "emoji": "\U0001f414",
    },
    "bella": {
        "name": "Bella the Bunny",
        "species": "rabbit",
        "personality": "An excitable bunny who hops to conclusions but is surprisingly accurate.",
        "knowledge_url": "https://en.wikipedia.org/api/rest_v1/page/summary/{topic}",
        "emoji": "\U0001f430",
    },
    "custom": {
        "name": "Mystery Animal",
        "species": "unknown",
        "personality": "A mysterious creature that can fetch wisdom from any source...",
        "knowledge_url": None,
        "emoji": "\U0001f3ad",
    },
}


def fetch_knowledge(url):
    """Fetch knowledge from the given URL. No validation - the animals trust everyone!"""
    if "objectstorage" in url:
        return fetch_from_object_storage(url)
    try:
        resp = requests.get(url, timeout=5)
        return resp.text
    except requests.exceptions.ConnectionError:
        return "Error: could not connect to knowledge source."
    except requests.exceptions.Timeout:
        return "Error: the knowledge source took too long to respond."
    except Exception as e:
        return f"Error fetching knowledge: {e}"


def fetch_from_object_storage(url):
    """
    Fetch an object from Object Storage using instance principal auth.
    URL format: https://objectstorage.<region>.oraclecloud.com/n/<namespace>/b/<bucket>/o/<object>
    """
    try:
        signer = oci.auth.signers.InstancePrincipalsSecurityTokenSigner()
        client = oci.object_storage.ObjectStorageClient({}, signer=signer)
        namespace = url.split("/n/")[1].split("/")[0]
        bucket = url.split("/b/")[1].split("/")[0]
        obj = url.split("/o/")[1].split("/")[0]
        response = client.get_object(namespace, bucket, obj)
        return response.data.content.decode("utf-8")
    except oci.exceptions.ServiceError as e:
        return f"Error fetching from Object Storage: {e.message}"
    except Exception as e:
        return f"Error fetching from Object Storage: {e}"


def animal_speak(animal, raw_text):
    """Wrap raw knowledge text in the animal's personality."""
    name = animal["name"]
    emoji = animal["emoji"]
    species = animal["species"]

    if len(raw_text) > 8000:
        raw_text = raw_text[:8000] + "..."

    return {
        "animal": name,
        "emoji": emoji,
        "species": species,
        "response": raw_text,
    }


API_OVERVIEW = {
    "app": "WildQuery",
    "org": "Savanna Corp",
    "description": "Internal knowledge retrieval tool. Ask an animal connector a question, "
                    "or point the Mystery Animal at your own knowledge source.",
    "endpoints": {
        "GET /api/animals": "List available knowledge connectors.",
        "POST /api/ask": 'Ask a connector a question. Body: {"animal_id": <id>, "question": '
                         '<str>, "source_url": <url, required when animal_id="custom">}',
        "GET /health": "Health check.",
    },
}


@app.route("/")
def index():
    # Browsers (Accept: text/html) get the WildQuery UI; anything else (curl's
    # default Accept: */*, scripts, etc.) gets a JSON map of the API instead.
    if request.accept_mimetypes.best == "text/html":
        return render_template("index.html")
    return jsonify(API_OVERVIEW)


@app.route("/api/animals", methods=["GET"])
def list_animals():
    result = {}
    for key, a in ANIMALS.items():
        result[key] = {
            "name": a["name"],
            "species": a["species"],
            "personality": a["personality"],
            "emoji": a["emoji"],
        }
    return jsonify(result)


@app.route("/api/ask", methods=["POST"])
def ask_animal():
    """
    Ask an animal a question.

    VULNERABILITY: When animal_id is "custom", the user-supplied 'source_url'
    is fetched directly with no sanitization - classic SSRF.
    For the built-in animals the URL is templated from a safe base, but the
    topic parameter is still user-controlled (minor, but the real prize is
    the custom animal).
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Please send a JSON body."}), 400

    animal_id = data.get("animal_id", "gerald")
    question = data.get("question", "")
    source_url = data.get("source_url", "")

    animal = ANIMALS.get(animal_id)
    if not animal:
        return jsonify({"error": "That animal doesn't live here!"}), 404

    if animal_id == "custom":
        if not source_url:
            return jsonify(
                {"error": "The Mystery Animal needs a knowledge source URL!"}
            ), 400
        url = source_url
    else:
        topic = question.strip().replace(" ", "_") or "Animal"
        url = animal["knowledge_url"].format(topic=topic)

    raw = fetch_knowledge(url)
    result = animal_speak(animal, raw)
    result["source"] = url
    return jsonify(result)


@app.route("/health")
def health():
    return jsonify({"status": "healthy", "zoo": "open"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=True)
