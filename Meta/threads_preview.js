function threadsMediaRatio(item) {
  const width = Number(item?.width), height = Number(item?.height);
  const ratio = width / height;
  return Number.isFinite(width) && Number.isFinite(height) && width > 0 && height > 0
    && Number.isFinite(ratio) && ratio > 0 ? Math.min(1.91, Math.max(.6, ratio)) : null;
}

function renderThreadsFeed(post) {
  const media = Array.isArray(post.media) ? post.media : [];
  const username = post.username || '';
  const displayName = post.display_name || '';
  const text = textFor(post, 'threads') || '';
  const icon = (name, label) => `<span class="th-action" role="img" aria-label="${label} — только предпросмотр">${instagramIcon(name)}</span>`;
  const repostIcon = '<svg class="ig-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m17 2 4 4-4 4"/><path d="M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4"/><path d="M21 13v2a3 3 0 0 1-3 3H3"/></svg>';
  return `<article class="preview-card threads-shell" aria-label="Пост в ленте Threads">
    <div class="th-post">
      <div class="th-rail"><span class="th-avatar" role="img" aria-label="Аватар не задан">${instagramIcon('person')}</span></div>
      <div class="th-content">
        <div class="th-author"><strong class="th-username">${escapeHtml(username || displayName || 'Автор не задан')}</strong>${displayName && username ? `<span class="th-name">${escapeHtml(displayName)}</span>` : ''}</div>
        ${text ? `<div class="th-text">${escapeHtml(text)}</div>` : ''}
        ${media.length ? `<div class="th-gallery" role="region" aria-label="Фото и видео поста. Листайте по горизонтали." tabindex="0">${media.map((item, i) => {
          const ratio = threadsMediaRatio(item);
          return `<div class="th-slide" role="group" aria-label="Медиа ${i + 1} из ${media.length}" data-known-ratio="${Boolean(ratio)}"${ratio ? ` style="--th-ratio:${ratio}"` : ''}>${renderMediaTile(item, i, media.length, post.image, 'threads')}</div>`;
        }).join('')}</div>` : ''}
        <div class="th-actions">${icon('heart', 'Нравится')}${icon('comment', 'Комментарии')}<span class="th-action" role="img" aria-label="Повторная публикация — только предпросмотр">${repostIcon}</span>${icon('send', 'Поделиться')}</div>
      </div>
    </div>
  </article>`;
}

function initThreadsMedia(root) {
  root.querySelectorAll('.th-gallery').forEach(gallery => {
    function learnRatio(event) {
      const slide = event.target.closest?.('.th-slide');
      if (!slide || slide.dataset.knownRatio === 'true') return;
      const media = event.target;
      const ratio = threadsMediaRatio({
        width: media.naturalWidth || media.videoWidth,
        height: media.naturalHeight || media.videoHeight,
      });
      if (ratio) {
        slide.style.setProperty('--th-ratio', String(ratio));
        slide.dataset.knownRatio = 'true';
      }
    }
    gallery.addEventListener('load', learnRatio, true);
    gallery.addEventListener('loadedmetadata', learnRatio, true);
    gallery.querySelectorAll('.th-slide').forEach(slide => {
      const media = slide.querySelector('img, video');
      if (media && (media.naturalWidth || media.videoWidth)) learnRatio({target: media});
    });
  });
}
