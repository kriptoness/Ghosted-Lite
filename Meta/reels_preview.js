// Reels visuals are requested only when the user opens the Reels tab.
const ReelsPreview = (() => {
  const draft = {
    count: 1,
    index: 0,
    status: 'idle',
    enabled: true,
    error: '',
    backgroundStyle: '',
    colorPalette: [],
    layout: '',
    cards: [{visual: '', instruction: '', liked: false, selected: false, imageUrl: '', imageStatus: 'idle', imageError: ''}],
  };
  let observer = null;
  let activeContainer = null;
  let visualsEndpoint = '';
  let imageEndpoint = '';
  let requestPromise = null;
  let batchGenerating = false;
  let batchProgress = 0;
  let platformSelected = false;
  let onPlatformSelect = null;

  function icon(name) {
    const paths = {
      brush: '<path d="m14 6 4-4 4 4-9 9-4-4 5-5Z"/><path d="M10 14c-5-2-7 2-6 4 0 2-2 3-2 3s7 2 9-2c1-2 0-4-1-5Z"/>',
      bulb: '<path d="M9 18h6m-5 3h4M8 14a7 7 0 1 1 8 0c-1 1-1 2-1 4H9c0-2 0-3-1-4Z"/>',
      heart: '<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1.1-1.1a5.5 5.5 0 0 0-7.8 7.8L12 21l8.8-8.6a5.5 5.5 0 0 0 0-7.8Z"/>',
      comment: '<path d="M21 11.7a9 9 0 1 0-4.4 7.8L22 21l-1.5-5.4a9 9 0 0 0 .5-3.9Z"/><path d="M8 11.5h.01M12 11.5h.01M16 11.5h.01"/>',
      bookmark: '<path d="M6 3h12v18l-6-4-6 4V3Z"/>',
      share: '<path d="m14 3 8 7-8 7v-5C8 12 4 15 2 20c0-10 5-14 12-14V3Z"/>',
      music: '<path d="M10 17V5l10-2v12M10 9l10-2"/><ellipse cx="7" cy="17" rx="3" ry="2.5"/><ellipse cx="17" cy="15" rx="3" ry="2.5"/>',
      search: '<circle cx="10.5" cy="10.5" r="7.5"/><path d="m16 16 5 5"/>',
      live: '<rect x="3" y="6" width="18" height="14" rx="4"/><path d="m8 2 4 4 4-4m-8 9h8"/>',
      home: '<path d="m3 10 9-8 9 8v11h-6v-7H9v7H3V10Z"/>',
      people: '<circle cx="9" cy="7" r="4"/><path d="M2 21v-3a7 7 0 0 1 14 0v3m0-18a4 4 0 0 1 0 8m3 3a6 6 0 0 1 3 5v2"/>',
      person: '<circle cx="12" cy="7" r="4"/><path d="M4 21v-2a8 8 0 0 1 16 0v2"/>',
      inbox: '<path d="M3 4h18v14h-6l-3 4-3-4H3V4Z"/><path d="M7 9h10M7 13h6"/>',
      plus: '<path d="M12 5v14M5 12h14"/>',
      left: '<path d="m14 5-7 7 7 7"/>',
      right: '<path d="m10 5 7 7-7 7"/>',
      close: '<path d="m6 6 12 12M6 18 18 6"/>',
      image: '<rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8" cy="8" r="1.5"/><path d="m3 17 6-6 4 4 3-3 5 5"/>',
      sparkle: '<path d="m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3Z"/>',
      more: '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
      camera: '<path d="M4 7h3l2-3h6l2 3h3a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2Z"/><circle cx="12" cy="13" r="4"/>',
      repost: '<path d="m17 2 4 4-4 4"/><path d="M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4"/><path d="M21 13v2a3 3 0 0 1-3 3H3"/>',
      reels: '<rect x="3" y="3" width="18" height="18" rx="5"/><path d="m10 8 6 4-6 4V8Z"/>',
    };
    return `<svg class="rl-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || ''}</svg>`;
  }

  function escape(value) {
    return String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;').replaceAll('"', '&quot;').replaceAll("'", '&#039;');
  }

  function imageOverlayMarkup(card) {
    const items = (card.text_elements || []).filter(item => item && typeof item.text === 'string');
    const emphases = ['bold', 'highlighted', 'outlined', 'none'];
    const headlineIndex = items.findIndex(item => item.type === 'headline');
    const legacyTitleIndex = items.findIndex(item => item.size === 'large');
    const titleIndex = headlineIndex >= 0 ? headlineIndex : legacyTitleIndex >= 0 ? legacyTitleIndex : 0;
    const orderedItems = items.length
      ? [items[titleIndex], ...items.filter((_item, index) => index !== titleIndex)] : [];
    const text = items.length ? `<div class="rl-image-copy" data-rl-image-copy data-rl-placement="top"
      data-rl-preferred-position="${escape(items[titleIndex].position || 'top')}">${orderedItems.map((item, index) => {
        const emphasis = emphases.includes(item.emphasis) ? item.emphasis : 'none';
        const role = item.type === 'headline' ? 'rl-copy-title'
          : item.type === 'supporting_text' ? 'rl-copy-subtitle'
            : index === 0 ? 'rl-copy-title' : 'rl-copy-subtitle';
        return `<span class="rl-image-text ${role} rl-emphasis-${emphasis}">${escape(item.text)}</span>`;
      }).join('')}</div>` : '';
    const emojiPositions = ['top-left', 'top-right', 'center-left', 'center-right', 'bottom-left', 'bottom-right'];
    const emojis = (card.emojis || []).map(item => {
      const position = emojiPositions.includes(item.position) ? item.position : 'top-right';
      return `<span class="rl-image-emoji rl-emoji-${position}" aria-label="Эмодзи ${escape(item.emoji)}">${escape(item.emoji)}</span>`;
    }).join('');
    return text || emojis ? `<div class="rl-image-overlays">${text}${emojis}</div>` : '';
  }

  function luminance(red, green, blue) {
    const linear = [red, green, blue].map(channel => {
      const value = channel / 255;
      return value <= .04045 ? value / 12.92 : ((value + .055) / 1.055) ** 2.4;
    });
    return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2];
  }

  function imageRegionStats(pixels, width, height, region) {
    const left = Math.max(0, Math.floor(region.x * width));
    const right = Math.min(width, Math.ceil((region.x + region.width) * width));
    const top = Math.max(0, Math.floor(region.y * height));
    const bottom = Math.min(height, Math.ceil((region.y + region.height) * height));
    const values = [];
    const channels = [[], [], []];
    let edgeTotal = 0, edgeCount = 0;
    for (let y = top; y < bottom; y += 2) {
      for (let x = left; x < right; x += 2) {
        const offset = (y * width + x) * 4;
        const red = pixels[offset] / 255, green = pixels[offset + 1] / 255, blue = pixels[offset + 2] / 255;
        const current = luminance(pixels[offset], pixels[offset + 1], pixels[offset + 2]);
        values.push(current);
        channels[0].push(red);
        channels[1].push(green);
        channels[2].push(blue);
        if (x + 2 < right) {
          const next = (y * width + x + 2) * 4;
          const colorEdge = (Math.abs(red - pixels[next] / 255)
            + Math.abs(green - pixels[next + 1] / 255)
            + Math.abs(blue - pixels[next + 2] / 255)) / 3;
          edgeTotal += Math.max(
            Math.abs(current - luminance(pixels[next], pixels[next + 1], pixels[next + 2])), colorEdge,
          );
          edgeCount++;
        }
        if (y + 2 < bottom) {
          const next = ((y + 2) * width + x) * 4;
          const colorEdge = (Math.abs(red - pixels[next] / 255)
            + Math.abs(green - pixels[next + 1] / 255)
            + Math.abs(blue - pixels[next + 2] / 255)) / 3;
          edgeTotal += Math.max(
            Math.abs(current - luminance(pixels[next], pixels[next + 1], pixels[next + 2])), colorEdge,
          );
          edgeCount++;
        }
      }
    }
    if (!values.length) return {mean: .5, deviation: 1, colorDeviation: 1, edges: 1, complexity: 1};
    const mean = values.reduce((sum, value) => sum + value, 0) / values.length;
    const variance = values.reduce((sum, value) => sum + (value - mean) ** 2, 0) / values.length;
    const deviation = Math.sqrt(variance);
    const colorVariance = channels.reduce((total, channel) => {
      const average = channel.reduce((sum, value) => sum + value, 0) / channel.length;
      return total + channel.reduce((sum, value) => sum + (value - average) ** 2, 0) / channel.length;
    }, 0) / channels.length;
    const colorDeviation = Math.sqrt(colorVariance);
    const edges = edgeCount ? edgeTotal / edgeCount : 0;
    return {mean, deviation, colorDeviation, edges,
      complexity: deviation * .45 + edges * .35 + colorDeviation * .20};
  }

  function preferredPlacement(position, blockHeight = .2) {
    const height = Math.min(.55, Math.max(.16, blockHeight));
    const bottom = .80 - height;
    if (position === 'center') return Math.max(.14, Math.min(bottom, .46 - height / 2));
    if (position === 'bottom') return Math.max(.14, bottom);
    return .14;
  }

  function chooseTextPlacement(pixels, width, height, blockHeight, preferred = 'top') {
    const copyHeight = Math.min(.55, Math.max(.16, blockHeight));
    const maxTop = .80 - copyHeight;
    const candidates = [
      {name: 'top', top: .14, bias: 0},
      {name: 'upper', top: .30, bias: .015},
      {name: 'middle', top: .43, bias: .025},
      {name: 'lower', top: .56, bias: .02},
      {name: 'bottom', top: Math.min(.80 - copyHeight, maxTop), bias: .035},
    ].map(item => ({...item, top: Math.min(item.top, maxTop)}))
      .filter((item, index, all) => all.findIndex(other => Math.abs(other.top - item.top) < .035) === index)
      .map(candidate => ({
        ...candidate,
        stats: imageRegionStats(pixels, width, height, {
          x: .075, y: candidate.top, width: .70, height: copyHeight,
        }),
      }));
    if (!candidates.length) return {top: preferredPlacement(preferred, copyHeight), stats: null, name: preferred};
    const top = candidates.find(candidate => candidate.name === 'top');
    // Keep the requested headline at the top whenever that area is visually quiet.
    const selected = top && top.stats.complexity <= .105
      ? top
      : candidates.reduce((best, candidate) => (
        candidate.stats.complexity + candidate.bias < best.stats.complexity + best.bias ? candidate : best
      ));
    return {top: selected.top, stats: selected.stats, name: selected.name};
  }

  function setImageTextPlacement(image) {
    const wrapper = image.closest('.rl-image-wrap');
    const copy = wrapper?.querySelector('[data-rl-image-copy]');
    if (!copy || !image.naturalWidth || !image.naturalHeight || !wrapper.clientWidth || !wrapper.clientHeight) return;
    const fallback = copy.dataset.tkPreferredPosition || 'top';
    const maximumTextHeight = wrapper.clientHeight * .48;
    let fontScale = 1;
    copy.style.setProperty('--rl-copy-scale', fontScale);
    while (copy.getBoundingClientRect().height > maximumTextHeight && fontScale > .54) {
      fontScale = Math.max(.54, fontScale - .08);
      copy.style.setProperty('--rl-copy-scale', fontScale.toFixed(2));
    }
    const preferredTop = preferredPlacement(
      fallback, copy.getBoundingClientRect().height / wrapper.clientHeight,
    );
    copy.style.top = `${(preferredTop * 100).toFixed(2)}%`;
    copy.dataset.tkPlacement = fallback;
    let stats = null;
    try {
      const canvas = document.createElement('canvas');
      canvas.width = 72;
      canvas.height = 128;
      const context = canvas.getContext('2d', {willReadFrequently: true});
      if (context) {
        const targetAspect = wrapper.clientWidth / wrapper.clientHeight;
        const sourceAspect = image.naturalWidth / image.naturalHeight;
        let sx = 0, sy = 0, sw = image.naturalWidth, sh = image.naturalHeight;
        if (sourceAspect > targetAspect) {
          sw = image.naturalHeight * targetAspect;
          sx = (image.naturalWidth - sw) / 2;
        } else {
          sh = image.naturalWidth / targetAspect;
          sy = (image.naturalHeight - sh) / 2;
        }
        context.drawImage(image, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
        const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
        const naturalHeight = copy.getBoundingClientRect().height / wrapper.clientHeight;
        const placement = chooseTextPlacement(
          pixels, canvas.width, canvas.height, naturalHeight + .055, fallback,
        );
        copy.style.top = `${(placement.top * 100).toFixed(2)}%`;
        copy.dataset.tkPlacement = placement.name;
        stats = placement.stats;
      }
    } catch (_error) {
      // Canvas may be unavailable in a restricted browser; use the prompt's position.
    }
    if (stats) {
      const blackContrast = (stats.mean + .05) / .05;
      const whiteContrast = 1.05 / (stats.mean + .05);
      const useDarkText = blackContrast >= whiteContrast;
      copy.classList.toggle('rl-copy-dark', useDarkText);
      copy.classList.toggle('rl-copy-light', !useDarkText);
      copy.classList.toggle('rl-copy-panel', stats.deviation > .13 || stats.colorDeviation > .16 || stats.complexity > .12
        || Math.max(blackContrast, whiteContrast) < 4.5);
    } else {
      copy.classList.add('rl-copy-light', 'rl-copy-panel');
    }
  }

  function positionImageTextOverlays(root) {
    root?.querySelectorAll('.rl-generated-image').forEach(image => {
      const apply = () => setImageTextPlacement(image);
      if (image.complete) apply();
      else image.addEventListener('load', apply, {once: true});
    });
  }

  function cardPlanNotes(card) {
    const notes = [];
    if (card.text_elements?.length) {
      notes.push(`<div><strong>Текст на карточке</strong><ul>${card.text_elements.map(item =>
        `<li>${escape(item.text)} <small>· ${escape(item.position || '')} · ${escape(item.size || '')}</small></li>`).join('')}</ul></div>`);
    }
    if (card.emojis?.length) {
      notes.push(`<div><strong>Эмодзи</strong><p>${card.emojis.map(item => escape(item.emoji)).join(' ' )}</p></div>`);
    }
    if (card.graphic_elements?.length) {
      notes.push(`<div><strong>Графические акценты</strong><ul>${card.graphic_elements.map(item =>
        `<li>${escape(item.element)} <small>· ${escape(item.position || '')}</small></li>`).join('')}</ul></div>`);
    }
    return notes.length ? `<div class="rl-plan-notes">${notes.join('')}</div>` : '';
  }

  function visualMarkup(index) {
    if (draft.status === 'loading') {
      return '<div class="rl-visual-state" role="status"><span class="rl-loading-mark"></span><strong>Составляем карточки…</strong><small>ИИ подбирает количество и описывает визуал каждой</small></div>';
    }
    if (draft.status === 'error') {
      return `<div class="rl-visual-state rl-visual-error" role="alert"><strong>${escape(draft.error || 'Не удалось составить карточки.')}</strong><button type="button" class="rl-retry" data-rl-action="retry">Повторить</button></div>`;
    }
    if (draft.status === 'disabled') {
      return '<div class="rl-visual-state"><strong>Reels отключён в настройках</strong><small>ИИ-запросы для этой площадки не отправляются. Включите Reels в меню «Площадки по умолчанию».</small></div>';
    }
    if (draft.status !== 'ready') {
      return '<div class="rl-visual-state"><strong>Готовим визуал карточек</strong></div>';
    }
    const card = draft.cards[index];
    if (card.imageUrl) {
      const overlay = card.imageStatus === 'generating'
        ? '<div class="rl-image-overlay" role="status"><span class="rl-loading-mark"></span><strong>Создаю изображение…</strong></div>'
        : card.imageError ? `<div class="rl-image-error" role="alert">${escape(card.imageError)}</div>` : '';
      return `<div class="rl-image-wrap"><img class="rl-generated-image" src="${escape(card.imageUrl)}" alt="Сгенерированная карточка ${index + 1}">${imageOverlayMarkup(card)}${overlay}</div>`;
    }
    const feedback = card.imageStatus === 'generating'
      ? '<small class="rl-image-feedback" role="status">Создаю изображение…</small>'
      : card.imageError ? `<small class="rl-image-feedback rl-image-feedback-error" role="alert">${escape(card.imageError)}</small>` : '';
    return `<div class="rl-visual-display"><span>ВИЗУАЛ · КАРТОЧКА ${index + 1}</span><p data-rl-card-text="${index}">${escape(card.visual)}</p>${cardPlanNotes(card)}${feedback}</div>`;
  }

  function content(profile = {}, caption = '') {
    const profileName = typeof profile.username === 'string' && profile.username.trim()
      ? `@${profile.username.replace(/^@/, '').trim()}` : 'Ваш профиль';
    const captionText = typeof caption === 'string' && caption.trim() ? caption : 'Предпросмотр Reels';
    return `<div class="rl-toolbar" data-rl-background>
        <label class="rl-count-label" for="rl-count">Карточки
          <span class="rl-count-value" id="rl-count" aria-label="Количество карточек">${draft.status === 'loading' ? '…' : draft.count}</span>
        </label>
        <button type="button" class="rl-style-button" data-rl-action="style">${icon('sparkle')}Стиль</button>
        <button type="button" class="rl-create-all" data-rl-action="create-all" ${draft.status !== 'ready' || !imageEndpoint || batchGenerating || draft.cards.every(card => card.imageUrl) ? 'disabled' : ''} aria-label="Создать все картинки" title="Создать все картинки">${icon('brush')}<span>${batchGenerating ? `Создание ${batchProgress}/${draft.count}…` : 'Создать все'}</span></button>
      </div>
      <div class="rl-frame">
        <div data-rl-background>
          <div class="rl-stage">
            <div class="rl-carousel" tabindex="0" role="region" aria-roledescription="карусель" aria-label="Карточки Reels">${Array.from({length: draft.count}, (_, i) =>
              `<div class="rl-slide" role="group" aria-roledescription="слайд" aria-label="Карточка ${i + 1} из ${draft.count}">${visualMarkup(i)}</div>`).join('')}</div>
            <div class="rl-statusbar"><span>9:41</span><span>●●●  ▰</span></div>
            <div class="rl-feed-header">
              <span class="rl-header-title">Reels</span>
              <div class="rl-feed-tabs"><span>Подписки</span><span class="is-active">Для вас</span></div>
              <button type="button" class="rl-icon-button" disabled aria-label="Камера">${icon('camera')}</button>
            </div>
            <span class="rl-counter" aria-live="polite">${draft.index + 1} / ${draft.count}</span>
            <button type="button" class="rl-arrow rl-prev" data-rl-action="previous" aria-label="Предыдущая карточка">${icon('left')}</button>
            <button type="button" class="rl-arrow rl-next" data-rl-action="next" aria-label="Следующая карточка">${icon('right')}</button>
            <div class="rl-actions" aria-label="Реакции Instagram Reels">
              <div class="rl-profile-action"><span class="rl-avatar">G</span><span class="rl-follow-plus">+</span></div>
              <button type="button" class="rl-icon-button rl-action-count rl-like" data-rl-action="like" aria-label="Нравится" aria-pressed="${draft.cards[draft.index].liked}" title="Нравится">${icon('heart')}<small>8,4 тыс.</small></button>
              <button type="button" class="rl-icon-button rl-action-count" disabled aria-label="Комментарии">${icon('comment')}<small>253</small></button>
              <button type="button" class="rl-icon-button rl-action-count" disabled aria-label="Репост">${icon('repost')}<small>46</small></button>
              <button type="button" class="rl-icon-button rl-action-count rl-create-one" data-rl-action="generate-image" ${!imageEndpoint || draft.status !== 'ready' || batchGenerating || draft.cards[draft.index].imageStatus === 'generating' ? 'disabled' : ''} aria-label="Создать изображение этой карточки" title="Создать изображение этой карточки">${icon('share')}<small>Отправить</small></button>
              <button type="button" class="rl-icon-button" disabled aria-label="Другие действия">${icon('more')}</button>
            </div>
            <div class="rl-dots" aria-label="Перейти к карточке">${Array.from({length: draft.count}, (_, i) =>
              `<button type="button" class="rl-dot" data-rl-action="slide" data-rl-index="${i}" aria-label="Карточка ${i + 1}" aria-current="${i === draft.index}"><span></span></button>`).join('')}</div>
            <span class="rl-album-art" aria-label="Обложка аудио">${icon('music')}</span>
            <div class="rl-post-footer">
              <div class="rl-account-line"><strong>${escape(profileName)}</strong><button type="button" disabled>Подписаться</button></div>
              <p class="rl-caption">${escape(captionText)}</p>
              <button type="button" class="rl-sound" data-rl-action="music">${icon('music')}<span>Оригинальная аудиодорожка · ваш профиль</span></button>
            </div>
          </div>
          <div class="rl-app-nav" aria-label="Интерфейс Reels">
            <span>${icon('home')}</span>
            <span>${icon('search')}</span>
            <span class="rl-app-create" aria-label="Добавить">${icon('plus')}</span>
            <span class="is-active">${icon('reels')}</span>
            <span>${icon('person')}</span>
          </div>
        </div>
        <div class="rl-overlay" hidden></div>
      </div>
      <div class="network-actions rl-footer-actions" data-rl-background>
        <button type="button" class="btn btn-edit" data-rl-action="visual">${icon('comment')} Изменить</button>
        <button type="button" class="btn btn-select ${platformSelected ? 'is-selected' : ''}" data-rl-action="select-platform" ${draft.status !== 'ready' || !draft.cards.every(card => card.imageUrl) ? 'disabled' : ''} aria-pressed="${platformSelected}">${platformSelected ? '✓ Выбрано' : 'Выбрать'}</button>
      </div>`;
  }

  function render(profile, caption) {
    return `<section class="network-section rl-preview" data-rl-root aria-label="Предпросмотр Reels">${content(profile, caption)}</section>`;
  }

  function init(root, generatedImageEndpoint, isEnabled = true, isSelected = false, selectionCallback = null) {
    imageEndpoint = generatedImageEndpoint || '';
    draft.enabled = Boolean(isEnabled);
    platformSelected = Boolean(isSelected);
    onPlatformSelect = selectionCallback;
    if (!draft.enabled && draft.status !== 'ready') draft.status = 'disabled';
    observer?.disconnect();
    observer = null;
    const container = root.querySelector('[data-rl-root]');
    if (!container) return;
    activeContainer = container;
    let panel = null;
    let opener = null;
    let styleTab = 'example';
    let musicTab = 'library';

    function updatePosition() {
      container.querySelector('.rl-counter').textContent = `${draft.index + 1} / ${draft.count}`;
      container.querySelector('.rl-prev').disabled = draft.index === 0;
      container.querySelector('.rl-next').disabled = draft.index === draft.count - 1;
      container.querySelector('.rl-like').setAttribute('aria-pressed', String(draft.cards[draft.index].liked));
      container.querySelectorAll('.rl-dot').forEach((dot, i) => dot.setAttribute('aria-current', String(i === draft.index)));
      container.querySelectorAll('.rl-slide').forEach((slide, i) => slide.setAttribute('aria-hidden', String(i !== draft.index)));
      const createOne = container.querySelector('.rl-create-one');
      const card = draft.cards[draft.index];
      createOne.disabled = !imageEndpoint || draft.status !== 'ready' || batchGenerating || card.imageStatus === 'generating';
      createOne.setAttribute('aria-label', `Сгенерировать изображение для карточки ${draft.index + 1}`);
      updateActionButtons(container);
    }

    function goTo(index) {
      draft.index = Math.max(0, Math.min(draft.count - 1, index));
      const carousel = container.querySelector('.rl-carousel');
      carousel.scrollLeft = draft.index * carousel.clientWidth;
      updatePosition();
    }

    function bindCarousel() {
      observer?.disconnect();
      const carousel = container.querySelector('.rl-carousel');
      carousel.addEventListener('scroll', () => {
        if (carousel.clientWidth <= 0) return;
        draft.index = Math.max(0, Math.min(draft.count - 1, Math.round(carousel.scrollLeft / carousel.clientWidth)));
        updatePosition();
      }, {passive: true});
      observer = new ResizeObserver(() => goTo(draft.index));
      observer.observe(carousel);
      goTo(draft.index);
    }

    function panelBody() {
      if (panel === 'visual') {
        const card = draft.cards[draft.index];
        return `<div class="rl-visual-editor">
          <label for="rl-visual-text">Карточка ${draft.index + 1} из ${draft.count}</label>
          <textarea id="rl-visual-text" data-rl-input="visual" placeholder="Описание будущей картинки…" spellcheck="true">${escape(card.visual)}</textarea>
          ${cardPlanNotes(card)}
          <div class="rl-prompt-bar">
            <input type="text" data-rl-input="instruction" aria-label="Инструкция для изменения визуала" placeholder="Что изменить?" value="${escape(card.instruction)}">
            <span class="rl-ai-label">ИИ</span>
            <button type="button" class="rl-icon-button" disabled aria-label="Изменить визуал с помощью ИИ">${icon('sparkle')}</button>
          </div>
        </div>`;
      }
      if (panel === 'style') {
        const palette = draft.colorPalette.length
          ? `<div class="rl-plan-palette">${draft.colorPalette.map(color => `<span>${escape(color)}</span>`).join('')}</div>`
          : '<p class="rl-plan-empty">Палитра не задана</p>';
        return `<div class="rl-style-heading"><span class="rl-style-mark">${icon('bulb')}</span><strong>${escape(draft.backgroundStyle || 'Единый стиль не задан')}</strong><button type="button" class="rl-small-button" disabled>Сменить</button></div>
          <div class="rl-panel-tabs" aria-label="Сведения о стиле">
            <button type="button" data-rl-action="style-example" aria-pressed="${styleTab === 'example'}">Пример</button>
            <button type="button" data-rl-action="style-description" aria-pressed="${styleTab === 'description'}">Описание</button>
          </div>
          <div class="rl-empty-style rl-style-details">${styleTab === 'example' ? `${icon('image')}${palette}` : `<span>${escape(draft.layout || 'Правила композиции не заданы')}</span>`}</div>`;
      }
      return `<div class="rl-music-current"><span class="rl-style-mark">${icon('music')}</span><strong>Музыка не выбрана</strong><button type="button" class="rl-small-button" disabled>Добавить</button></div>
        <label class="rl-search">${icon('search')}<input type="search" placeholder="Поиск музыки" aria-label="Поиск музыки"></label>
        <div class="rl-panel-tabs" aria-label="Разделы музыки">
          <button type="button" data-rl-action="music-library" aria-pressed="${musicTab === 'library'}">Библиотека</button>
          <button type="button" data-rl-action="music-favorites" aria-pressed="${musicTab === 'favorites'}">Избранное</button>
        </div>
        <div class="rl-empty-music">${icon('music')}<span>${musicTab === 'library' ? 'В библиотеке пока нет музыки' : 'Пока нет избранных треков'}</span></div>`;
    }

    function drawPanel() {
      const overlay = container.querySelector('.rl-overlay');
      const titles = {visual: 'Визуал', style: 'Стиль карточек', music: 'Музыка'};
      overlay.innerHTML = `<div class="rl-scrim" data-rl-action="close-panel"></div>
        <section class="rl-sheet" role="dialog" aria-modal="true" aria-labelledby="rl-sheet-title" tabindex="-1">
          <div class="rl-sheet-handle" aria-hidden="true"></div>
          <div class="rl-sheet-header"><h2 id="rl-sheet-title">${titles[panel]}</h2><button type="button" class="rl-icon-button" data-rl-action="close-panel" aria-label="Закрыть">${icon('close')}</button></div>
          <div class="rl-sheet-body">${panelBody()}</div>
        </section>`;
      overlay.hidden = false;
      container.querySelectorAll('[data-rl-background]').forEach(element => { element.inert = true; });
      container.querySelector('.rl-sheet').focus({preventScroll: true});
    }

    function closePanel() {
      panel = null;
      const overlay = container.querySelector('.rl-overlay');
      overlay.hidden = true;
      overlay.replaceChildren();
      container.querySelectorAll('[data-rl-background]').forEach(element => { element.inert = false; });
      if (opener?.isConnected) opener.focus({preventScroll: true});
    }

    container.addEventListener('click', event => {
      const button = event.target.closest('[data-rl-action]');
      if (!button || button.disabled) return;
      const action = button.dataset.tkAction;
      if (action === 'previous') goTo(draft.index - 1);
      if (action === 'next') goTo(draft.index + 1);
      if (action === 'slide') goTo(Number(button.dataset.tkIndex));
      if (action === 'retry') loadVisuals();
      if (action === 'generate-image') generateImage(draft.index);
      if (action === 'create-all') generateAllImages();
      if (action === 'select-platform') {
        if (!allImagesReady()) return;
        platformSelected = !platformSelected;
        onPlatformSelect?.(platformSelected);
        updateActionButtons(container);
      }
      if (action === 'like') {
        draft.cards[draft.index].liked = !draft.cards[draft.index].liked;
        updatePosition();
      }
      if (['visual', 'style', 'music'].includes(action)) {
        opener = button;
        panel = action;
        drawPanel();
      }
      if (action === 'close-panel') closePanel();
      if (action.startsWith('style-') || action.startsWith('music-')) {
        if (action.startsWith('style-')) styleTab = action.slice(6);
        else musicTab = action.slice(6);
        drawPanel();
        container.querySelector(`[data-rl-action="${action}"]`).focus({preventScroll: true});
      }
    });
    container.addEventListener('input', event => {
      const field = event.target.dataset.tkInput;
      if (field === 'visual' || field === 'instruction') {
        draft.cards[draft.index][field] = event.target.value;
        if (field === 'visual') {
          const display = container.querySelector(`[data-rl-card-text="${draft.index}"]`);
          if (display) display.textContent = event.target.value;
        }
      }
    });
    container.addEventListener('keydown', event => {
      if (panel) {
        if (event.key === 'Escape') { event.preventDefault(); closePanel(); }
        if (event.key === 'Tab') {
          const sheet = container.querySelector('.rl-sheet');
          const focusable = [...sheet.querySelectorAll('button:not(:disabled), input, textarea, [tabindex="0"]')];
          const first = focusable[0], last = focusable[focusable.length - 1];
          if (event.shiftKey && (event.target === first || event.target === sheet)) { event.preventDefault(); last?.focus(); }
          if (!event.shiftKey && event.target === last) { event.preventDefault(); first?.focus(); }
        }
        return;
      }
      if (!event.target.matches('.rl-carousel') || !['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
      event.preventDefault();
      goTo(draft.index + (event.key === 'ArrowRight' ? 1 : -1));
    });
    bindCarousel();
  }

  function allImagesReady() {
    return draft.status === 'ready' && draft.cards.length > 0
      && draft.cards.every(card => card.imageStatus === 'ready' && Boolean(card.imageUrl));
  }

  function updateActionButtons(container = activeContainer) {
    if (!container?.isConnected) return;
    const createAll = container.querySelector('.rl-create-all');
    if (createAll) {
      createAll.disabled = !imageEndpoint || draft.status !== 'ready' || batchGenerating
        || draft.cards.every(card => card.imageUrl);
      createAll.querySelector('span').textContent = batchGenerating
        ? `Создание ${batchProgress}/${draft.count}…` : 'Создать все';
    }
    const select = container.querySelector('.rl-footer-actions .btn-select');
    if (select) {
      select.disabled = !allImagesReady();
      select.classList.toggle('is-selected', platformSelected);
      select.setAttribute('aria-pressed', String(platformSelected));
      select.textContent = platformSelected ? '✓ Выбрано' : 'Выбрать';
    }
    const createOne = container.querySelector('.rl-create-one');
    if (createOne) createOne.disabled = !imageEndpoint || draft.status !== 'ready'
      || batchGenerating || draft.cards[draft.index].imageStatus === 'generating';
  }

  function refresh() {
    if (!activeContainer?.isConnected) return;
    activeContainer.innerHTML = content();
    const carousel = activeContainer.querySelector('.rl-carousel');
    observer?.disconnect();
    carousel.addEventListener('scroll', () => {
      if (carousel.clientWidth <= 0) return;
      draft.index = Math.max(0, Math.min(draft.count - 1, Math.round(carousel.scrollLeft / carousel.clientWidth)));
      activeContainer.querySelector('.rl-counter').textContent = `${draft.index + 1} / ${draft.count}`;
      activeContainer.querySelectorAll('.rl-slide').forEach((slide, i) => slide.setAttribute('aria-hidden', String(i !== draft.index)));
      activeContainer.querySelectorAll('.rl-dot').forEach((dot, i) => dot.setAttribute('aria-current', String(i === draft.index)));
      activeContainer.querySelector('.rl-like').setAttribute('aria-pressed', String(draft.cards[draft.index].liked));
      const createOne = activeContainer.querySelector('.rl-create-one');
      createOne.disabled = !imageEndpoint || draft.status !== 'ready' || batchGenerating
        || draft.cards[draft.index].imageStatus === 'generating';
      createOne.setAttribute('aria-label', `Сгенерировать изображение для карточки ${draft.index + 1}`);
    }, {passive: true});
    observer = new ResizeObserver(() => {
      carousel.scrollLeft = draft.index * carousel.clientWidth;
      positionImageTextOverlays(activeContainer);
    });
    observer.observe(carousel);
    carousel.scrollLeft = draft.index * carousel.clientWidth;
    activeContainer.querySelector('.rl-counter').textContent = `${draft.index + 1} / ${draft.count}`;
    activeContainer.querySelector('.rl-prev').disabled = draft.index === 0;
    activeContainer.querySelector('.rl-next').disabled = draft.index === draft.count - 1;
    activeContainer.querySelector('.rl-like').setAttribute('aria-pressed', String(draft.cards[draft.index].liked));
    const createOne = activeContainer.querySelector('.rl-create-one');
    const currentCard = draft.cards[draft.index];
    createOne.disabled = !imageEndpoint || draft.status !== 'ready' || currentCard.imageStatus === 'generating';
    createOne.setAttribute('aria-label', `Сгенерировать изображение для карточки ${draft.index + 1}`);
    activeContainer.querySelectorAll('.rl-dot').forEach((dot, index) => dot.setAttribute('aria-current', String(index === draft.index)));
    activeContainer.querySelectorAll('.rl-slide').forEach((slide, index) => slide.setAttribute('aria-hidden', String(index !== draft.index)));
    positionImageTextOverlays(activeContainer);
    updateActionButtons(activeContainer);
  }

  async function generateImage(index, fromBatch = false) {
    if (draft.status !== 'ready' || !imageEndpoint || !draft.cards[index]) return;
    if (batchGenerating && !fromBatch) return;
    const card = draft.cards[index];
    if (card.imageStatus === 'generating') return;
    card.imageStatus = 'generating';
    card.imageError = '';
    refresh();
    try {
      const response = await fetch(imageEndpoint, {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({card_index: index, visual: [
          draft.backgroundStyle ? `Единый стиль карусели: ${draft.backgroundStyle}` : '',
          draft.colorPalette.length ? `Общая палитра: ${draft.colorPalette.join(', ')}` : '',
          draft.layout ? `Общие правила композиции: ${draft.layout}` : '',
          card.graphic_elements?.length ? `Графические акценты: ${card.graphic_elements.map(item => `${item.element} (${item.position || 'без заданной позиции'})`).join('; ')}` : '',
          `Сцена карточки: ${card.visual}`,
        ].filter(Boolean).join('\n').slice(0, 8000)}),
        credentials: 'same-origin',
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || 'Не удалось создать изображение.');
      const expectedUrl = `${imageEndpoint}/${index}`;
      if (data.image_url !== expectedUrl) throw new Error('Сервер вернул некорректную ссылку изображения.');
      card.imageUrl = `${expectedUrl}?v=${Date.now()}`;
      card.imageStatus = 'ready';
    } catch (error) {
      card.imageStatus = 'error';
      card.imageError = error.message || 'Не удалось создать изображение. Попробуйте ещё раз.';
    } finally {
      refresh();
    }
  }

  async function generateAllImages() {
    if (batchGenerating || draft.status !== 'ready' || !imageEndpoint) return;
    batchGenerating = true;
    batchProgress = 0;
    refresh();
    try {
      for (let index = 0; index < draft.cards.length; index++) {
        if (draft.cards[index].imageUrl) continue;
        batchProgress = index + 1;
        refresh();
        await generateImage(index, true);
      }
    } finally {
      batchGenerating = false;
      batchProgress = 0;
      refresh();
    }
  }

  async function loadVisuals() {
    if (!draft.enabled) {
      draft.status = 'disabled';
      refresh();
      return;
    }
    if (draft.status === 'ready') return;
    if (requestPromise) return requestPromise;
    if (!visualsEndpoint) return;
    draft.status = 'loading';
    draft.error = '';
    refresh();
    requestPromise = (async () => {
      try {
        const response = await fetch(visualsEndpoint, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: '{}',
          credentials: 'same-origin',
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.error || 'Не удалось составить карточки.');
        if (!Array.isArray(data.cards) || data.cards.length < 1 || data.cards.length > 7
            || data.cards.some(card => !card || typeof card.visual !== 'string' || !card.visual.trim())) {
          throw new Error('ИИ вернул некорректное описание карточек. Попробуйте ещё раз.');
        }
        draft.backgroundStyle = typeof data.background_style === 'string' ? data.background_style : '';
        draft.colorPalette = Array.isArray(data.color_palette)
          ? data.color_palette.filter(color => typeof color === 'string').slice(0, 5) : [];
        draft.layout = typeof data.layout === 'string' ? data.layout : '';
        draft.cards = data.cards.map(card => ({
          visual: card.visual,
          text_elements: Array.isArray(card.text_elements) ? card.text_elements.filter(item => item && typeof item.text === 'string') : [],
          emojis: Array.isArray(card.emojis) ? card.emojis.filter(item => item && typeof item.emoji === 'string') : [],
          graphic_elements: Array.isArray(card.graphic_elements) ? card.graphic_elements.filter(item => item && typeof item.element === 'string') : [],
          instruction: '', liked: false, selected: false,
          imageUrl: '', imageStatus: 'idle', imageError: '',
        }));
        draft.count = draft.cards.length;
        draft.index = 0;
        draft.status = 'ready';
      } catch (error) {
        draft.status = 'error';
        draft.error = error.message || 'Не удалось составить карточки. Попробуйте ещё раз.';
      } finally {
        requestPromise = null;
        refresh();
      }
    })();
    return requestPromise;
  }

  function ensureVisuals(endpoint) {
    visualsEndpoint = endpoint || '';
    if (draft.status === 'idle' || draft.status === 'error') loadVisuals();
  }

  return {render, init, ensureVisuals};
})();
