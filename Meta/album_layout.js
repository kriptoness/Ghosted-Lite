/* Aspect-aware Telegram-style album geometry, in source attachment order.
 * Algorithm reference (special cases and row scoring):
 * https://github.com/telegramdesktop/tdesktop/blob/dev/Telegram/SourceFiles/ui/grouped_layout.cpp
 * This module is DOM-independent; coordinates are scaled by the preview UI.
 */
function telegramAlbumLayout(input, width = 420, minimum = 100, gap = 3, forceRows = false) {
  const ratios = input.map(value => Number.isFinite(value) && value > 0 ? value : 1);
  const n = ratios.length;
  const rect = (x, y, w, h) => ({x, y, width: w, height: h});
  const finish = items => {
    // Degenerate source geometry must never produce negative CSS dimensions.
    if (!forceRows && items.some(item => item.width <= 0 || item.height <= 0)) {
      return telegramAlbumLayout(ratios, width, minimum, gap, true);
    }
    return {items,
      width: Math.max(1, ...items.map(item => item.x + item.width)),
      height: Math.max(1, ...items.map(item => item.y + item.height))};
  };
  if (!n) return finish([]);
  if (n === 1) return finish([rect(0, 0, width, width / ratios[0])]);
  // Telegram sends at most ten files per album. Preserve larger legacy previews.
  if (n > 10) {
    let y = 0;
    const items = [];
    for (let start = 0; start < n; start += 10) {
      const group = telegramAlbumLayout(ratios.slice(start, start + 10), width, minimum, gap);
      items.push(...group.items.map(item => ({...item, y: item.y + y})));
      y += group.height + gap;
    }
    return finish(items);
  }
  const average = (1 + ratios.reduce((sum, value) => sum + value, 0)) / n;
  const shape = ratios.map(r => r > 1.2 ? 'w' : r < .8 ? 'n' : 'q').join('');
  const [a, b, c, d] = ratios;
  const round = Math.round;
  if (!forceRows && n < 5 && ratios.every(r => r <= 2)) {
    if (n === 2) {
      if (shape === 'ww' && average > 1.4 && b - a < .2) {
        const h = round(Math.min(width / a, width / b, (width - gap) / 2));
        return finish([rect(0, 0, width, h), rect(0, h + gap, width, h)]);
      }
      let left, right;
      if (shape === 'ww' || shape === 'qq') {
        left = Math.floor((width - gap) / 2);
        right = left;
      } else {
        right = Math.min(round(Math.max(.4 * (width - gap),
          (width - gap) / a / (1 / a + 1 / b))), width - gap - round(minimum * 1.5));
        left = width - gap - right;
      }
      const h = Math.min(width, round(Math.min(left / a, right / b)));
      return finish([rect(0, 0, left, h), rect(left + gap, 0, right, h)]);
    }
    if (n === 3 && shape[0] === 'n') {
      const bottom = round(Math.min((width - gap) / 2, b * (width - gap) / (c + b)));
      const top = width - bottom - gap;
      const right = Math.max(minimum, round(Math.min((width - gap) / 2, bottom * c, top * b)));
      const left = Math.min(round(width * a), width - gap - right);
      return finish([rect(0, 0, left, width), rect(left + gap, 0, right, top),
        rect(left + gap, top + gap, right, bottom)]);
    }
    if (n === 3) {
      const top = round(Math.min(width / a, (width - gap) * .66));
      const left = Math.floor((width - gap) / 2);
      const bottom = Math.min(width - top - gap, round(Math.min(left / b, left / c)));
      return finish([rect(0, 0, width, top), rect(0, top + gap, left, bottom),
        rect(left + gap, top + gap, width - left - gap, bottom)]);
    }
    if (shape[0] === 'w') {
      const top = round(Math.min(width / a, (width - gap) * .66));
      const natural = round((width - 2 * gap) / (b + c + d));
      const left = Math.max(minimum, round(Math.min((width - 2 * gap) * .4, natural * b)));
      const right = round(Math.max(minimum, (width - 2 * gap) * .33, natural * d));
      const middle = width - left - right - 2 * gap;
      const bottom = Math.min(width - top - gap, natural);
      return finish([rect(0, 0, width, top), rect(0, top + gap, left, bottom),
        rect(left + gap, top + gap, middle, bottom), rect(width - right, top + gap, right, bottom)]);
    }
    const left = round(Math.min(width * a, (width - gap) * .6));
    const natural = round((width - 2 * gap) / (1 / b + 1 / c + 1 / d));
    const top = round(natural / b), middle = round(natural / c);
    const right = Math.max(minimum, Math.min(width - left - gap, natural));
    return finish([rect(0, 0, left, width), rect(left + gap, 0, right, top),
      rect(left + gap, top + gap, right, middle),
      rect(left + gap, top + middle + 2 * gap, right, width - top - middle - 2 * gap)]);
  }
  const cropped = ratios.map(r => average > 1.1 ? Math.max(1, Math.min(2.75, r)) : Math.max(.6667, Math.min(1, r)));
  let best = null;
  function consider(counts) {
    let offset = 0;
    const heights = counts.map(count => {
      const sum = cropped.slice(offset, offset + count).reduce((s, r) => s + r, 0);
      offset += count;
      return (width - (count - 1) * gap) / sum;
    });
    const total = heights.reduce((s, h) => s + h, 0) + gap * (counts.length - 1);
    let score = Math.abs(total - Math.floor(width * 4 / 3));
    if (Math.min(...heights) < minimum) score *= 1.5;
    if (counts.some((count, i) => i > 0 && counts[i - 1] > count)) score *= 1.5;
    if (!best || score < best.score) best = {counts, heights, score};
  }
  function enumerate(rows, counts = [], remaining = n) {
    if (rows === 0) { if (!remaining) consider(counts); return; }
    const limit = rows + counts.length === 3 && counts.length === 1 && average < .85 ? 4 : 3;
    for (let count = 1; count <= Math.min(limit, remaining - rows + 1); count++) {
      enumerate(rows - 1, [...counts, count], remaining - count);
    }
  }
  for (let rows = 2; rows <= 4; rows++) enumerate(rows);
  const items = [];
  let index = 0, y = 0;
  best.counts.forEach((count, row) => {
    const height = round(best.heights[row]);
    let x = 0;
    for (let col = 0; col < count; col++) {
      const w = col === count - 1 ? width - x : round(cropped[index] * best.heights[row]);
      items.push(rect(x, y, w, height));
      x += w + gap;
      index++;
    }
    y += height + gap;
  });
  return finish(items);
}
