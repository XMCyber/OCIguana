const animalsGrid   = document.getElementById("animals-grid");
const animalPicker  = document.getElementById("animal-picker");
const chatSection   = document.getElementById("chat-section");
const animalHeader  = document.getElementById("animal-header");
const messagesEl    = document.getElementById("messages");
const welcomeMsg    = document.getElementById("welcome-msg");
const askForm       = document.getElementById("ask-form");
const questionInput = document.getElementById("question-input");
const sourceRow     = document.getElementById("source-row");
const sourceUrl     = document.getElementById("source-url");
const backBtn       = document.getElementById("back-btn");

let animals = {};
let currentAnimalId = null;

async function loadAnimals() {
  const res = await fetch("/api/animals");
  animals = await res.json();
  renderAnimalCards();
}

function renderAnimalCards() {
  animalsGrid.innerHTML = "";
  for (const [id, a] of Object.entries(animals)) {
    const card = document.createElement("div");
    card.className = "source-card";
    card.dataset.animal = id;
    card.innerHTML =
      '<div class="indicator">' + a.name.charAt(0) + "</div>" +
      '<div class="name">' + a.name + "</div>" +
      '<div class="type">' + a.species + " connector</div>" +
      '<div class="desc">' + a.personality + "</div>";
    card.addEventListener("click", () => selectAnimal(id));
    animalsGrid.appendChild(card);
  }
}

function selectAnimal(id) {
  currentAnimalId = id;
  const a = animals[id];

  animalHeader.innerHTML =
    '<span class="indicator">' + a.name.charAt(0) + "</span>" +
    '<span class="name">' + a.name + "</span>";

  messagesEl.innerHTML = "";
  addBotMessage(
    a.name,
    id === "custom"
      ? "Custom endpoint connector. Provide a URL and a query to fetch data from any external source."
      : "Connected to " + a.name + ". " + a.personality + " Enter a query below."
  );

  if (id === "custom") {
    sourceRow.classList.remove("hidden");
  } else {
    sourceRow.classList.add("hidden");
    sourceUrl.value = "";
  }

  animalPicker.classList.add("hidden");
  chatSection.classList.remove("hidden");
  questionInput.focus();
}

backBtn.addEventListener("click", () => {
  chatSection.classList.add("hidden");
  animalPicker.classList.remove("hidden");
  currentAnimalId = null;
});

askForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const question = questionInput.value.trim();
  if (!question) return;

  addUserMessage(question);
  questionInput.value = "";

  const typingEl = addTypingIndicator();

  const body = { animal_id: currentAnimalId, question };
  if (currentAnimalId === "custom") {
    body.source_url = sourceUrl.value.trim();
  }

  try {
    const res = await fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    typingEl.remove();

    if (data.error) {
      addBotMessage("System", data.error);
    } else {
      addBotMessage(data.animal, data.response, data.source);
    }
  } catch (err) {
    typingEl.remove();
    addBotMessage("System", "Connection error. Please try again.");
  }
});

function addUserMessage(text) {
  const div = document.createElement("div");
  div.className = "message user-message";
  div.textContent = text;
  messagesEl.appendChild(div);
  scrollToBottom();
}

function addBotMessage(name, body, source) {
  const div = document.createElement("div");
  div.className = "message bot-message";
  let html = '<div class="msg-header">' + escapeHtml(name) + '</div><div class="msg-body">' + escapeHtml(body) + "</div>";
  if (source) {
    html += '<div class="msg-source">' + escapeHtml(source) + "</div>";
  }
  div.innerHTML = html;
  messagesEl.appendChild(div);
  scrollToBottom();
}

function addTypingIndicator() {
  const div = document.createElement("div");
  div.className = "message bot-message typing-indicator";
  div.innerHTML = "<span></span><span></span><span></span>";
  messagesEl.appendChild(div);
  scrollToBottom();
  return div;
}

function scrollToBottom() {
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function escapeHtml(str) {
  const d = document.createElement("div");
  d.textContent = str;
  return d.innerHTML;
}

loadAnimals();
