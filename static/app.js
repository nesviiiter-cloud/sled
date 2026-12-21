import { snapshot, viewProduct, createOrder, acceptOrder } from './store.js';

let products = [];
const $ = id => document.getElementById(id);
const money = price => price + ' уч. ед.';
const item = id => products.find(p => p.id === id);
function node(tag, text, className) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (className) el.className = className;
  return el;
}
function button(label, fn, primary = false) {
  const el = node('button', label, primary ? 'button primary' : 'button');
  el.type = 'button';
  el.onclick = async () => {
    el.disabled = true;
    try { await fn(); }
    catch (e) { announce('Действие не выполнено. ' + e.message); }
    finally { el.disabled = false; }
  };
  return el;
}
function art(p) {
  const frame = node('div', null, 'art ' + p.art);
  frame.setAttribute('aria-hidden', 'true');
  const cover = node('div', null, 'cover');
  cover.append(node('b', p.label), node('i'));
  frame.append(cover);
  return frame;
}
function empty(title, description) {
  const el = node('div', null, 'empty');
  el.append(node('strong', title), node('p', description));
  return el;
}
let timer;
function announce(message) {
  clearTimeout(timer);
  $('feedback').textContent = message;
  timer = setTimeout(() => { $('feedback').textContent = ''; }, 5500);
}

const dialog = $('product-dialog');
async function openProduct(id) {
  const p = await viewProduct(id);
  const checkoutKey = crypto.randomUUID();
  refresh();
  const content = node('div', null, 'detail');
  const title = node('h2', p.name);
  title.id = 'product-title';
  content.append(art(p), node('span', p.category + ' / #' + p.id, 'meta'), title,
    node('p', p.desc, 'description'), node('p', money(p.price), 'price'),
    button('Оформить заказ', async () => {
      const event = await createOrder(p.id, checkoutKey);
      dialog.close();
      refresh();
      announce('Заказ № ' + event.orderId + ' создан.');
    }, true));
  $('product-detail').replaceChildren(content);
  dialog.showModal();
}
function renderCatalog() {
  $('catalog').replaceChildren();
  for (const p of products) {
    const card = node('article', null, 'card');
    const body = node('div', null, 'card-content');
    const open = button('Открыть карточку', () => openProduct(p.id));
    open.setAttribute('aria-label', 'Открыть карточку «' + p.name + '»');
    body.append(node('div', p.category + ' / #' + p.id, 'meta'), node('h3', p.name),
      node('p', money(p.price), 'price'), open);
    card.append(art(p), body);
    $('catalog').append(card);
  }
}
function renderOrders(rows) {
  $('order-count').textContent = rows.length;
  const blocks = rows.slice().reverse().map(row => {
    const box = node('article', null, 'order');
    const head = node('div', null, 'order-top');
    head.append(node('h3', '№ ' + row.id), node('span', row.status, 'tag'));
    box.append(head, node('p', item(row.productId).name), node('div', 'Покупатель ' + row.buyer, 'meta'));
    if (row.status === 'Создан') box.append(button('Принять как продавец S03', async () => {
      await acceptOrder(row.id);
      refresh();
      announce('Продавец S03 принял заказ № ' + row.id + '.');
    }, true));
    return box;
  });
  $('orders').replaceChildren(...(blocks.length ? blocks : [empty('Заказов пока нет', 'Оформленный заказ появится здесь. Затем его сможет принять продавец S03.')]));
}

const sourceTitles = { timeline: 'Хронология', http: 'HTTP-журнал', app: 'Журнал приложения', db: 'Таблица orders' };
let source = 'timeline';
function timestamp(value) {
  return value.replace('T', ' ').replace('Z', '');
}
function table(headers, rows) {
  const wrap = node('div', null, 'scroll');
  wrap.tabIndex = 0;
  const grid = node('table');
  grid.setAttribute('aria-label', sourceTitles[source]);
  const head = grid.createTHead().insertRow();
  headers.forEach(h => { const cell = node('th', h); cell.scope = 'col'; head.append(cell); });
  const body = grid.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    row.forEach(value => { tr.insertCell().textContent = value ?? '—'; });
  }
  wrap.append(grid);
  return wrap;
}
function timeline(events, http) {
  const requests = new Map(http.map(row => [row.requestId, row]));
  const list = node('ol', null, 'events');
  for (const e of events) {
    const line = node('li');
    const messages = {
      view: 'Открыта карточка «' + item(e.productId).name + '»',
      create: 'Создан заказ № ' + e.orderId,
      accept: 'Принят заказ № ' + e.orderId
    };
    const request = requests.get(e.requestId);
    const trace = request ? request.method + ' ' + request.path + ' · ' + request.code : 'HTTP-запись отсутствует';
    line.append(node('small', timestamp(e.at) + ' UTC · ' + e.requestId),
      node('p', messages[e.action]), node('code', trace),
      node('div', e.type + ' · ' + e.actor + ' · товар #' + e.productId, 'meta'));
    list.append(line);
  }
  return list;
}
function renderRecords({ orders, events, http }) {
  const count = { db: orders.length, http: http.length, app: events.length, timeline: events.length }[source];
  $('source-title').textContent = sourceTitles[source];
  $('record-count').textContent = count;
  document.querySelectorAll('[data-source]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.source === source)));
  let result;
  if (!count) {
    result = source === 'db' ? empty('Таблица пуста', 'Первая строка появится после оформления заказа.')
      : empty('Событий пока нет', 'Откройте карточку любого товара на витрине.');
  } else if (source === 'timeline') {
    result = timeline(events, http);
  } else if (source === 'http') {
    result = table(['Время (UTC)', 'Запрос', 'Метод', 'Путь', 'Код'], http.map(e => [timestamp(e.at), e.requestId, e.method, e.path, e.code]));
  } else if (source === 'app') {
    result = table(['Время (UTC)', 'Запрос', 'Событие', 'Участник', 'Товар', 'Заказ'], events.map(e => [timestamp(e.at), e.requestId, e.type, e.actor, e.productId, e.orderId]));
  } else {
    result = table(['Заказ', 'Товар', 'Покупатель', 'Статус', 'Создан (UTC)', 'Обновлён (UTC)'],
      orders.map(r => [r.id, r.productId, r.buyer, r.status, timestamp(r.created), timestamp(r.updated)]));
  }
  $('records').replaceChildren(result);
}
document.querySelectorAll('[data-source]').forEach(b => {
  b.onclick = () => { source = b.dataset.source; if (lastState) renderRecords(lastState); };
});
let lastState;
let latestRequest = 0;
const chat = $('order-chat');
const chatToggle = $('chat-toggle');
const feed = $('chat-feed');
let chatVersion = '';

function renderChat(state) {
  if (chat.hidden || !state) return;
  const messages = state.orders.map(order => ({
    at: order.created, orderId: order.id, sender: 'Система',
    body: 'Оформлен заказ № ' + order.id + ' · «' + item(order.productId).name + '».'
  }));
  for (const delivery of state.deliveries) {
    messages.push({
      at: delivery.at, orderId: delivery.orderId, sender: 'Администратор',
      body: 'Заказ № ' + delivery.orderId + ' доставлен. Координаты: ' + delivery.coordinates
    });
  }
  messages.sort((left, right) => left.at.localeCompare(right.at) || left.orderId - right.orderId);
  const version = JSON.stringify(messages);
  if (chatVersion === version) return;
  chatVersion = version;
  const followLatest = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 35;
  const bubbles = messages.map(message => {
    const bubble = node('article', null, 'chat-bubble');
    if (message.sender === 'Администратор') bubble.classList.add('chat-admin');
    const heading = node('div', null, 'chat-byline');
    const date = new Date(message.at);
    const time = node('time', date.toLocaleString('ru-RU', {
      day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', timeZone: 'UTC'
    }) + ' UTC');
    time.dateTime = message.at;
    heading.append(node('strong', message.sender), time);
    bubble.append(heading, node('p', message.body));
    return bubble;
  });
  feed.replaceChildren(...(bubbles.length ? bubbles : [empty('Заказов пока нет', 'Оформите заказ на витрине. Здесь появятся его номер и название товара.')]));
  if (followLatest) feed.scrollTop = feed.scrollHeight;
}
function setChatOpen(open) {
  chat.hidden = !open;
  chatToggle.setAttribute('aria-expanded', String(open));
  if (open) {
    renderChat(lastState);
    feed.scrollTop = feed.scrollHeight;
    $('chat-close').focus({ preventScroll: true });
  } else {
    chatToggle.focus({ preventScroll: true });
  }
}
chatToggle.onclick = () => setChatOpen(chat.hidden);
$('chat-close').onclick = () => setChatOpen(false);
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !chat.hidden && !dialog.open) setChatOpen(false);
});

async function refresh() {
  const sequence = ++latestRequest;
  try {
    const data = await snapshot();
    if (sequence !== latestRequest) return;
    $('connection').hidden = true;
    if (JSON.stringify(products) !== JSON.stringify(data.products)) {
      products = data.products;
      renderCatalog();
    }
    if (JSON.stringify(lastState) !== JSON.stringify(data)) {
      renderOrders(data.orders);
      renderRecords(data);
      lastState = data;
      renderChat(data);
    }
  } catch {
    if (sequence !== latestRequest) return;
    $('connection').textContent = 'Нет связи с API. Проверьте, запущен ли server.py. Повторяем подключение…';
    $('connection').hidden = false;
  }
}
function route() {
  const current = location.hash === '#research' ? 'research' : 'market';
  if (dialog.open) dialog.close();
  for (const name of ['market', 'research']) {
    $(name).hidden = name !== current;
    const link = $('link-' + name);
    if (name === current) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  document.title = (current === 'market' ? 'Витрина' : 'Исследователь') + ' · СЛЕД';
  refresh();
}
window.addEventListener('hashchange', route);
async function poll() {
  if (!document.hidden) await refresh();
  window.setTimeout(poll, 2000);
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
window.setTimeout(poll, 2000);
route();
