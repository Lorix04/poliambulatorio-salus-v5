export function normalizePage(payload = {}, fallbackPage = 1) {
  const page = Number(payload.page) || fallbackPage;
  const pageSize = Number(payload.page_size) || 25;
  const items = Array.isArray(payload.items) ? payload.items : [];
  const total = Number.isFinite(Number(payload.total)) ? Number(payload.total) : items.length;
  return {
    items,
    page,
    pageSize,
    total,
    hasPrevious: Boolean(payload.links?.previous) || page > 1,
    hasNext: Boolean(payload.links?.next) || page * pageSize < total,
  };
}

export async function collectAllPages(loadPage, { pageSize = 100, maxPages = 1000 } = {}) {
  const items = [];
  const seen = new Set();
  for (let page = 1; page <= maxPages; page += 1) {
    const current = normalizePage((await loadPage(page, pageSize)).payload, page);
    for (const item of current.items) {
      const key = item.public_id ?? `${page}:${items.length}`;
      if (!seen.has(key)) { seen.add(key); items.push(item); }
    }
    if (!current.hasNext) return { items, total: current.total };
  }
  throw new Error("La lista supera il limite operativo previsto.");
}
