var chatForm = document.getElementById('chat-form');
var messageInput = document.getElementById('message-input');
var messagesContainer = document.getElementById('messages');
var sessionId = null;

function addMessage(content, isUser) {
  var msgDiv = document.createElement('div');
  msgDiv.className = 'message ' + (isUser ? 'user' : 'bot');

  var contentDiv = document.createElement('div');
  contentDiv.className = 'message-content';

  if (isUser) {
    contentDiv.innerHTML = '<p>' + escapeHtml(content) + '</p>';
  } else {
    contentDiv.innerHTML = formatMarkdown(content);
  }

  msgDiv.appendChild(contentDiv);
  messagesContainer.appendChild(msgDiv);
  messagesContainer.scrollTop = messagesContainer.scrollHeight;
}

function addLoadingMessage() {
  var msgDiv = document.createElement('div');
  msgDiv.className = 'message bot';
  msgDiv.id = 'loading-msg';

  var contentDiv = document.createElement('div');
  contentDiv.className = 'message-content';
  contentDiv.innerHTML = '<p class="loading-dots">Thinking</p>';

  msgDiv.appendChild(contentDiv);
  messagesContainer.appendChild(msgDiv);
  messagesContainer.scrollTop = messagesContainer.scrollHeight;
}

function removeLoadingMessage() {
  var el = document.getElementById('loading-msg');
  if (el) el.remove();
}

function escapeHtml(text) {
  var div = document.createElement('div');
  div.textContent = text;
  return div.innerHTML;
}

function formatMarkdown(text) {
  var html = escapeHtml(text);

  html = html.replace(/```([\s\S]*?)```/g, '<pre><code>$1</code></pre>');
  html = html.replace(/`([^`]+)`/g, '<code>$1</code>');
  html = html.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  html = html.replace(/\*([^*]+)\*/g, '<em>$1</em>');
  html = html.replace(/^- (.+)$/gm, '<li>$1</li>');

  html = html.split('\n\n').map(function(p) {
    p = p.trim();
    if (!p) return '';
    if (p.startsWith('<pre>') || p.startsWith('<ul>')) return p;
    return '<p>' + p + '</p>';
  }).join('');

  html = html.replace(/([^>])\n([^<])/g, '$1<br>$2');

  return html || '<p>' + text + '</p>';
}

chatForm.addEventListener('submit', async function(e) {
  e.preventDefault();

  var message = messageInput.value.trim();
  if (!message) return;

  addMessage(message, true);
  messageInput.value = '';
  messageInput.disabled = true;
  chatForm.querySelector('button').disabled = true;

  addLoadingMessage();

  try {
    var body = { message: message };
    if (sessionId) body.session_id = sessionId;

    var resp = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });

    removeLoadingMessage();

    var data = await resp.json();
    if (data.session_id) sessionId = data.session_id;

    if (data.error) {
      addMessage('Error: ' + data.error, false);
    } else {
      addMessage(data.response, false);
    }
  } catch (err) {
    removeLoadingMessage();
    addMessage('Connection error. Please try again.', false);
  }

  messageInput.disabled = false;
  chatForm.querySelector('button').disabled = false;
  messageInput.focus();
});

messageInput.addEventListener('keydown', function(e) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    chatForm.dispatchEvent(new Event('submit'));
  }
});
