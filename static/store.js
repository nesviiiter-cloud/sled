async function api(path, options = {}) {
  const response = await fetch(path, { cache: 'no-store', ...options });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Ошибка API: ' + response.status);
  return data;
}

export const snapshot = () => api('/api/state');
export const viewProduct = id => api('/api/items/' + id);
export const createOrder = (productId, checkoutKey) => api('/api/orders', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json', 'Idempotency-Key': checkoutKey },
  body: JSON.stringify({ productId })
});
export const acceptOrder = id => api('/api/orders/' + id, {
  method: 'PATCH',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ status: 'Принят' })
});
