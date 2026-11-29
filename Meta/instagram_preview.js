/* Instagram feed presentation, independent of Telegram's album geometry.
 * Uses escaped server data and the common media renderer. No social API calls.
 */
const instagramPreviewState = {index: 0, captionExpanded: false};
let instagramResizeObserver = null;

function instagramIcon(name) {
  const shapes = {
    heart: '<path d="M20.8 4.9a5.5 5.5 0 0 0-7.8 0L12 6l-1-1.1a5.5 5.5 0 0 0-7.8 7.8L12 21l8.8-8.3a5.5 5.5 0 0 0 0-7.8Z"/>',
    comment: '<path d="M21 11.7a9 9 0 1 0-4.4 7.8L22 21l-1.5-5.4a9 9 0 0 0 .5-3.9Z"/>',
    send: '<path d="m22 2-7.5 20-4-8.5L2 9.5 22 2Z"/><path d="M22 2 10.5 13.5"/>',
    save: '<path d="M5 3h14v19l-7-5-7 5V3Z"/>',
    menu: '<circle cx="4" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none"/><circle cx="20" cy="12" r="1.4" fill="currentColor" stroke="none"/>',
    person: '<circle cx="12" cy="8" r="3.5"/><path d="M5 21v-2a7 7 0 0 1 14 0v2"/>',
    prev: '<path d="m14 6-6 6 6 6"/>',
    next: '<path d="m10 6 6 6-6 6"/>',
  };
  return `<svg class="ig-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${shapes[name] || ''}</svg>`;
}

function instagramMediaRatio(media) {
  const width = Number(media?.width), height = Number(media?.height);
  const ratio = width / height;
  return Number.isFinite(width) && Number.isFinite(height) && width > 0 && height > 0
    && Number.isFinite(ratio) && ratio > 0 ? Math.min(1.91, Math.max(.8, ratio)) : null;
}

function renderInstagramFeed(post) {
  const media = Array.isArray(post.media) ? post.media : [];
  const caption = textFor(post, 'instagram') || '';
  const username = post.username || '';
  const ratio = instagramMediaRatio(media[0]);
  const index = Math.min(instagramPreviewState.index, Math.max(0, media.length - 1));
  const icon = (name, label, extra = '') => `<span class="${extra}" role="img" aria-label="${label} — только предпросмотр">${instagramIcon(name)}</span>`;
  return `<article class="preview-card instagram-shell" aria-label="Пост в ленте Instagram">
    <header class="ig-head">
      <span class="ig-avatar" role="img" aria-label="Аватар не задан">${instagramIcon('person')}</span>
      <strong class="ig-username">${escapeHtml(username || post.display_name || 'Автор не задан')}</strong>
      ${icon('menu', 'Меню поста', 'ig-menu')}
    </header>
    ${media.length ? `<div class="ig-carousel-wrap">
      <div class="ig-viewport" tabindex="0" role="region" aria-roledescription="карусель" aria-label="Фото и видео поста. Листайте или используйте стрелки клавиатуры." data-known-ratio="${Boolean(ratio)}" style="--ig-ratio:${ratio || .8}">
        ${media.map((item, i) => `<div class="ig-slide" role="group" aria-roledescription="слайд" aria-label="${i + 1} из ${media.length}">${renderMediaTile(item, i, media.length, post.image, 'instagram')}</div>`).join('')}
      </div>
      ${media.length > 1 ? `<button type="button" class="ig-arrow ig-prev" aria-label="Предыдущее вложение"${index === 0 ? ' disabled' : ''}>${instagramIcon('prev')}</button><button type="button" class="ig-arrow ig-next" aria-label="Следующее вложение"${index === media.length - 1 ? ' disabled' : ''}>${instagramIcon('next')}</button>` : ''}
    </div>` : ''}
    <div class="ig-actions">
      ${icon('heart', 'Нравится')}${icon('comment', 'Комментарии')}${icon('send', 'Поделиться')}
      ${media.length > 1 ? `<div class="ig-dots" style="--ig-dots-width:${Math.min(5, media.length) * 9}px" aria-hidden="true"><div class="ig-dots-track">${media.map((_, i) => `<span class="ig-dot${i === index ? ' is-active' : ''}"></span>`).join('')}</div></div><span class="ig-sr-only ig-position" aria-live="polite" aria-atomic="true">Вложение ${index + 1} из ${media.length}</span>` : ''}
      ${icon('save', 'Сохранить', 'ig-save')}
    </div>
    ${caption ? `<div class="ig-caption${instagramPreviewState.captionExpanded ? '' : ' is-collapsed'}"><div class="ig-caption-content" id="instagram-caption">${username ? `<strong>${escapeHtml(username)}</strong> ` : ''}${escapeHtml(caption)}</div><button type="button" class="ig-more" aria-expanded="false" aria-controls="instagram-caption" hidden>… ещё</button></div>` : ''}
  </article>`;
}

function initInstagramPreview(root) {
  if (instagramResizeObserver) instagramResizeObserver.disconnect();
  instagramResizeObserver = null;
  const card = root.querySelector('.instagram-shell');
  if (!card) return;
  const viewport = card.querySelector('.ig-viewport');
  const slides = viewport ? Array.from(viewport.children) : [];
  const prev = card.querySelector('.ig-prev'), next = card.querySelector('.ig-next');
  const dots = Array.from(card.querySelectorAll('.ig-dot'));
  const dotsTrack = card.querySelector('.ig-dots-track');
  const position = card.querySelector('.ig-position');
  const caption = card.querySelector('.ig-caption');
  const more = card.querySelector('.ig-more');
  let index = Math.min(instagramPreviewState.index, Math.max(0, slides.length - 1));

  function showPosition() {
    instagramPreviewState.index = index;
    if (prev) prev.disabled = index === 0;
    if (next) next.disabled = index === slides.length - 1;
    const start = Math.max(0, Math.min(index - 2, dots.length - 5));
    dots.forEach((dot, i) => {
      dot.classList.toggle('is-active', i === index);
      dot.classList.toggle('is-small', Math.abs(i - index) >= 2);
    });
    if (dotsTrack) dotsTrack.style.transform = `translateX(${-start * 9}px)`;
    if (position) position.textContent = `Вложение ${index + 1} из ${slides.length}`;
    slides.forEach((slide, i) => {
      // Offscreen slides stay laid out for native swipe, but cannot receive focus.
      slide.inert = i !== index;
      if (i !== index) slide.querySelectorAll('video').forEach(video => video.pause());
    });
  }

  function goTo(target) {
    if (!viewport || !viewport.clientWidth) return;
    index = Math.max(0, Math.min(target, slides.length - 1));
    // Immediate scrolling avoids selection races; touch uses native scrolling.
    viewport.scrollLeft = index * viewport.clientWidth;
    showPosition();
  }

  function measureCaption() {
    if (!caption || !more) return;
    const content = caption.querySelector('.ig-caption-content');
    more.hidden = instagramPreviewState.captionExpanded || content.scrollHeight <= content.clientHeight + 1;
  }

  if (more) more.addEventListener('click', () => {
    instagramPreviewState.captionExpanded = true;
    caption.classList.remove('is-collapsed');
    more.setAttribute('aria-expanded', 'true');
    more.hidden = true;
  });
  if (prev) prev.addEventListener('click', () => goTo(index - 1));
  if (next) next.addEventListener('click', () => goTo(index + 1));
  if (viewport) {
    viewport.scrollLeft = index * viewport.clientWidth;
    viewport.addEventListener('scroll', () => {
      if (!viewport.clientWidth) return;
      const current = Math.max(0, Math.min(Math.round(viewport.scrollLeft / viewport.clientWidth), slides.length - 1));
      if (current !== index) { index = current; showPosition(); }
    }, {passive: true});
    viewport.addEventListener('keydown', event => {
      // Do not steal video-player shortcuts or key events from links/buttons.
      if (event.target !== viewport || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
        event.preventDefault();
        goTo(index + (event.key === 'ArrowRight' ? 1 : -1));
      }
    });
    // Older records have no dimensions: learn only the first slide's geometry.
    function learnRatio(event) {
      if (viewport.dataset.knownRatio === 'true' || !slides[0]?.contains(event.target)) return;
      const node = event.target;
      const ratio = instagramMediaRatio({width: node.naturalWidth || node.videoWidth, height: node.naturalHeight || node.videoHeight});
      if (ratio) {
        viewport.style.setProperty('--ig-ratio', String(ratio));
        viewport.dataset.knownRatio = 'true';
      }
    }
    viewport.addEventListener('load', learnRatio, true);
    viewport.addEventListener('loadedmetadata', learnRatio, true);
    const first = slides[0]?.querySelector('img, video');
    if (first) learnRatio({target: first});
  }
  showPosition();
  measureCaption();
  if (typeof ResizeObserver !== 'undefined') {
    instagramResizeObserver = new ResizeObserver(() => {
      if (viewport) viewport.scrollLeft = index * viewport.clientWidth;
      measureCaption();
    });
    if (viewport) instagramResizeObserver.observe(viewport);
    if (caption) instagramResizeObserver.observe(caption);
  }
}
