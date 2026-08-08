const lookupForm = document.getElementById("lookup-form");
const animalInput = document.getElementById("animal-input");
const resultEl = document.getElementById("result");
const animalList = document.getElementById("animal-list");

async function loadAnimals() {
  const resp = await fetch("/api/animals");
  const animals = await resp.json();
  animalList.innerHTML = "";
  animals.forEach(function(a) {
    const card = document.createElement("div");
    card.className = "asset-tile" + (a.status === "quarantine" ? " quarantine" : "");
    card.innerHTML =
      '<div class="tile-id">' + a.animal_id + "</div>" +
      '<div class="tile-name">' + a.name + "</div>" +
      '<div class="tile-species">' + a.species + "</div>" +
      '<div class="tile-status"><span class="status-badge ' + a.status + '">' + a.status + "</span></div>";
    card.addEventListener("click", function() {
      animalInput.value = a.animal_id;
      lookupForm.dispatchEvent(new Event("submit"));
    });
    animalList.appendChild(card);
  });
}

lookupForm.addEventListener("submit", async function(e) {
  e.preventDefault();
  const animalId = animalInput.value.trim();
  if (!animalId) return;

  resultEl.classList.remove("hidden");
  resultEl.innerHTML = '<div class="loading-msg">Searching...</div>';

  try {
    const resp = await fetch("/api/lookup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ animal_id: animalId }),
    });
    const data = await resp.json();
    if (data.error) {
      resultEl.innerHTML = '<div class="error-msg">' + data.error + "</div>";
    } else {
      resultEl.innerHTML =
        '<div class="asset-card">' +
        '<div class="asset-card-header">' + data.name + "</div>" +
        '<table class="asset-details">' +
        "<tr><td>Asset ID</td><td>" + data.animal_id + "</td></tr>" +
        "<tr><td>Species</td><td>" + data.species + "</td></tr>" +
        "<tr><td>Exhibit</td><td>" + data.exhibit + "</td></tr>" +
        "<tr><td>Keeper</td><td>" + data.keeper + "</td></tr>" +
        '<tr><td>Status</td><td><span class="status-badge ' + data.status + '">' + data.status + "</span></td></tr>" +
        "</table></div>";
    }
  } catch (err) {
    resultEl.innerHTML = '<div class="error-msg">Connection error</div>';
  }
});

loadAnimals();
