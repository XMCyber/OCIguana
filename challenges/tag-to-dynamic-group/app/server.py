import json
import requests
from flask import Flask, render_template, request, jsonify
import oci

app = Flask(__name__)

# Fallback animal data (used if buckets are unreachable)
FALLBACK_ANIMALS = {
    "ZA-001": {"name": "Simba", "species": "Lion", "exhibit": "African Savanna", "keeper": "Alice Chen", "status": "active"},
    "ZA-002": {"name": "Patches", "species": "Giraffe", "exhibit": "African Savanna", "keeper": "Bob Martinez", "status": "active"},
    "ZA-003": {"name": "Ziggy", "species": "Zebra", "exhibit": "Plains Walk", "keeper": "Carol Davis", "status": "active"},
    "ZA-004": {"name": "Tank", "species": "Rhinoceros", "exhibit": "Rhino Refuge", "keeper": "Dave Wilson", "status": "quarantine"},
    "ZA-005": {"name": "Coco", "species": "Chimpanzee", "exhibit": "Primate House", "keeper": "Eve Thompson", "status": "active"},
}

# Cache for animal data to avoid hitting buckets on every request
_animals_cache = None
_animals_cache_time = 0
_animals_cache_ttl = 60  # seconds

IMDS_BASE = "http://169.254.169.254"


def get_instance_principal_signer():
    return oci.auth.signers.InstancePrincipalsSecurityTokenSigner()


def get_instance_metadata():
    """Fetch instance metadata from IMDS v2."""
    try:
        headers = {"Authorization": "Bearer Oracle"}
        resp = requests.get(f"{IMDS_BASE}/opc/v2/instance/", headers=headers, timeout=2)
        return resp.json()
    except Exception as e:
        return {"error": str(e)}


def load_animals_from_bucket():
    """
    Load animal data from Object Storage with fallback logic:
    1. Try prod-secrets/animals.json (if instance is in prod dynamic group)
    2. Fall back to dev-data/animals.json (if instance is in dev dynamic group)
    3. Fall back to FALLBACK_ANIMALS if both fail

    Results are cached for 60 seconds to avoid excessive API calls.
    """
    global _animals_cache, _animals_cache_time

    # Return cached data if still fresh
    import time
    if _animals_cache is not None and (time.time() - _animals_cache_time) < _animals_cache_ttl:
        return _animals_cache

    try:
        metadata = get_instance_metadata()
        if "error" in metadata:
            print(f"[ANIMALS] IMDS error: {metadata['error']}, using fallback")
            _animals_cache = FALLBACK_ANIMALS
            _animals_cache_time = time.time()
            return _animals_cache

        # Get Object Storage namespace
        try:
            signer = get_instance_principal_signer()
            client = oci.object_storage.ObjectStorageClient({}, signer=signer)
            namespace = client.get_namespace().data
        except Exception as e:
            print(f"[ANIMALS] Could not determine namespace: {e}, using fallback")
            _animals_cache = FALLBACK_ANIMALS
            _animals_cache_time = time.time()
            return _animals_cache

        # Try prod bucket first, then dev bucket
        buckets_to_try = [
            ("ociguana-tag-privesc-prod-secrets", "PROD"),
            ("ociguana-tag-privesc-dev-data", "DEV"),
        ]

        for bucket_name, env in buckets_to_try:
            try:
                response = client.get_object(namespace, bucket_name, "animals.json")
                content = response.data.content.decode("utf-8")
                animals = json.loads(content)
                print(f"[ANIMALS] Loaded {len(animals)} animals from {env} bucket")
                _animals_cache = animals
                _animals_cache_time = time.time()
                return animals
            except oci.exceptions.ServiceError as e:
                if e.status == 404:
                    print(f"[ANIMALS] animals.json not found in {env} bucket")
                elif e.status == 401 or e.status == 403:
                    print(f"[ANIMALS] Access denied to {env} bucket (not in {env.lower()} dynamic group)")
                else:
                    print(f"[ANIMALS] Error reading {env} bucket: {e.message}")
                continue
            except Exception as e:
                print(f"[ANIMALS] Unexpected error reading {env} bucket: {e}")
                continue

        # If both buckets failed, use fallback
        print(f"[ANIMALS] All buckets failed, using fallback data")
        _animals_cache = FALLBACK_ANIMALS
        _animals_cache_time = time.time()
        return _animals_cache

    except Exception as e:
        print(f"[ANIMALS] Critical error in load_animals_from_bucket: {e}, using fallback")
        _animals_cache = FALLBACK_ANIMALS
        _animals_cache_time = time.time()
        return _animals_cache


# --- Public routes ---

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/lookup", methods=["POST"])
def lookup():
    data = request.get_json()
    animal_id = data.get("animal_id", "").strip().upper()
    if not animal_id:
        return jsonify({"error": "Please provide an animal ID"}), 400

    animals = load_animals_from_bucket()
    animal = animals.get(animal_id)
    if not animal:
        return jsonify({"error": f"No record found for animal {animal_id}"}), 404
    return jsonify({"animal_id": animal_id, **animal})


@app.route("/api/animals", methods=["GET"])
def list_animals():
    animals = load_animals_from_bucket()
    result = []
    for animal_id, animal in animals.items():
        result.append({"animal_id": animal_id, "name": animal["name"], "species": animal["species"], "status": animal["status"]})
    return jsonify(result)


# --- Debug / admin routes ---
# VULNERABILITY: These endpoints expose instance metadata and OCI API access
# through the instance principal. An attacker discovering these endpoints can
# enumerate the instance's tags and IAM context, then exploit the tag-update
# permission to escalate privileges.

@app.route("/api/debug/instance", methods=["GET"])
def debug_instance():
    """Returns instance metadata from IMDS - exposes instance OCID, compartment, tags."""
    metadata = get_instance_metadata()
    return jsonify(metadata)


@app.route("/api/debug/tags", methods=["GET"])
def debug_tags():
    """Returns current defined tags on this instance via the OCI Compute API."""
    try:
        metadata = get_instance_metadata()
        instance_id = metadata.get("id")
        if not instance_id:
            return jsonify({"error": "Could not determine instance OCID"}), 500

        signer = get_instance_principal_signer()
        compute = oci.core.ComputeClient({}, signer=signer)
        instance = compute.get_instance(instance_id).data
        return jsonify({
            "instance_id": instance_id,
            "display_name": instance.display_name,
            "defined_tags": instance.defined_tags,
            "freeform_tags": instance.freeform_tags,
            "lifecycle_state": instance.lifecycle_state,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/debug/update-tag", methods=["POST"])
def debug_update_tag():
    """
    Update a defined tag on this instance.

    VULNERABILITY: This is the privesc vector. The instance principal has
    "use instances" + "use tag-namespaces" permission in the compartment,
    so it can change its own tags. Changing Iguana.Environment from "dev"
    to "prod" moves the instance into the prod dynamic group.
    """
    data = request.get_json()
    namespace = data.get("namespace", "")
    key = data.get("key", "")
    value = data.get("value", "")

    if not all([namespace, key, value]):
        return jsonify({"error": "Provide namespace, key, and value"}), 400

    try:
        metadata = get_instance_metadata()
        instance_id = metadata.get("id")
        if not instance_id:
            return jsonify({"error": "Could not determine instance OCID"}), 500

        signer = get_instance_principal_signer()
        compute = oci.core.ComputeClient({}, signer=signer)

        instance = compute.get_instance(instance_id).data
        current_tags = dict(instance.defined_tags) if instance.defined_tags else {}

        if namespace not in current_tags:
            current_tags[namespace] = {}
        current_tags[namespace][key] = value

        compute.update_instance(
            instance_id,
            oci.core.models.UpdateInstanceDetails(defined_tags=current_tags),
        )

        return jsonify({
            "status": "success",
            "message": f"Tag {namespace}.{key} updated to '{value}'",
            "defined_tags": current_tags,
        })
    except oci.exceptions.ServiceError as e:
        return jsonify({"error": e.message}), e.status
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/debug/read-bucket", methods=["POST"])
def debug_read_bucket():
    """
    Read an object from Object Storage using the instance principal.
    Before the tag change, only dev-data is accessible.
    After changing to prod, prod-secrets becomes accessible.
    """
    data = request.get_json()
    namespace = data.get("namespace", "")
    bucket = data.get("bucket", "")
    obj = data.get("object", "")

    if not all([namespace, bucket, obj]):
        return jsonify({"error": "Provide namespace, bucket, and object"}), 400

    try:
        signer = get_instance_principal_signer()
        client = oci.object_storage.ObjectStorageClient({}, signer=signer)
        response = client.get_object(namespace, bucket, obj)
        content = response.data.content.decode("utf-8")
        return jsonify({"bucket": bucket, "object": obj, "content": content})
    except oci.exceptions.ServiceError as e:
        return jsonify({"error": e.message, "status": e.status}), e.status
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/debug/reload-animals", methods=["POST"])
def debug_reload_animals():
    """Force reload animal data from buckets by clearing the cache."""
    global _animals_cache, _animals_cache_time
    _animals_cache = None
    _animals_cache_time = 0
    animals = load_animals_from_bucket()
    return jsonify({
        "status": "success",
        "message": "Animal data reloaded",
        "count": len(animals),
        "source": "prod" if len(animals) > 5 else ("dev" if len(animals) == 5 else "fallback")
    })


@app.route("/health")
def health():
    return jsonify({"status": "healthy", "service": "zoo-animal-registry"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=True)
