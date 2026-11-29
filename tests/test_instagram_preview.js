/* Offline JS/DOM-contract tests. Run: node tests/test_instagram_preview.js.
 * Or call testInstagramPreview(renderedHtml) in a JS runtime.
 * Native browser layout/swipes still require the visual fixture.
 */
function testInstagramPreview(page) {
  let assertions = 0;
  const check = (ok, message) => { assertions++; if (!ok) throw Error(message); };
  const scripts = [...page.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(match => match[1]).join('\n');
  const root = {innerHTML: '', querySelector: () => null, querySelectorAll: () => []};
  const events = {};
  let backgroundPauses = 0;
  let networkRequests = 0;
  const visualRequests = [];
  const document = {
    documentElement: {dataset: {}},
    getElementById: id => id === 'theme-toggle' ? {setAttribute() {}} : root,
    querySelector: () => null,
    querySelectorAll: selector => selector === '#preview-root video'
      ? [{pause() { backgroundPauses++; }}] : [],
    addEventListener: (event, handler) => { events[event] = handler; },
  };
  const observers = [];
  class Observer {
    constructor(callback) { this.callback = callback; observers.push(this); }
    observe() {}
    disconnect() { this.disconnected = true; }
  }
  const api = new Function('document', 'window', 'localStorage', 'ResizeObserver', 'fetch', scripts + `
    return {state, networks, instagramPreviewState, renderInstagram, renderThreads, renderTelegram,
      renderThreadsFeed, initInstagramPreview, initThreadsMedia,
      instagramMediaRatio, threadsMediaRatio};
  `)(document, {matchMedia: () => ({matches: false, addEventListener() {}})},
      {getItem: () => null, setItem() {}}, Observer,
      (url, options) => {
        if (/\/(tiktok|reels)-visuals$/.test(url)) {
          visualRequests.push({url, options});
          return Promise.resolve({ok: true, json: async () => ({cards: [{visual: 'Офлайн тестовая карточка'}]})});
        }
        networkRequests++;
        return Promise.reject(Error('Unexpected network call in offline test'));
      });
  const post = {read_only: true, instagram_text: 'Подпись 💛\nВторой абзац',
    telegram_text: 'Telegram', threads_text: 'Threads',
    platform_profiles: {instagram: {username: 'my_profile'}}, media: []};
  let html = api.renderInstagram(post);
  check(html.includes('my_profile'), 'Uses configured profile');
  check(html.includes('<strong>my_profile</strong> Подпись'), 'Inline username and caption');
  check(!html.includes('ig-viewport'), 'No invented media on text-only posts');
  check(!html.includes('platform-label'), 'No helper header inside feed card');
  check(!html.includes('Подписаться'), 'No invented follow state');
  check((html.match(/<svg /g) || []).length === 6, 'Avatar, menu and four vector action icons');
  check(!/[♡💬↗▢]/u.test(html), 'No emoji icon substitutes');
  check(!api.renderInstagram({...post, instagram_text: ''}).includes('class="ig-caption'), 'No empty caption placeholder');
  const anonymous = api.renderInstagram({...post, username: 'source_channel', platform_profiles: {}});
  check(anonymous.includes('Автор не задан') && !anonymous.includes('source_channel'), 'No source-channel identity leak');
  const longText = 'Полный текст 💛\n'.repeat(500) + 'КОНЕЦ';
  check(api.renderInstagram({...post, instagram_text: longText}).includes(longText), 'Long caption fully retained');
  const attack = '<img src=x onerror="alert(1)">';
  html = api.renderInstagram({...post, instagram_text: attack,
    platform_profiles: {instagram: {username: attack}}});
  check(!html.includes(attack) && html.includes('&lt;img'), 'Caption and username HTML escaped');
  for (let count = 1; count <= 9; count++) {
    const media = Array.from({length: count}, (_, i) => ({type: i % 2 ? 'video' : 'image',
      source: '/media/' + i, poster: '/poster/' + i, width: 800, height: 1000}));
    html = api.renderInstagram({...post, media});
    check((html.match(/class="ig-slide"/g) || []).length === count, 'All slides retained: ' + count);
    check(!html.includes('media-gallery'), 'No Telegram mosaic: ' + count);
    check(html.includes('--ig-ratio:0.8'), '4:5 aspect ratio: ' + count);
    check(html.includes('ig-dots-track') === (count > 1), 'Dots only on carousel: ' + count);
    if (count > 1) {
      check(html.includes('<video controls playsinline') && html.includes('/poster/1'), 'Video with poster retained');
      check(html.indexOf('/media/0') < html.indexOf('/media/1'), 'Media order retained');
    }
  }
  for (const [width, height, expected] of [[800, 1000, .8], [1000, 500, 1.91], [0, 0, null], [-1, 10, null], [Infinity, 3, null], [1e308, 1e-308, null]]) {
    check(api.instagramMediaRatio({width, height}) === expected, 'Safe ratio ' + width + ':' + height);
  }

  function node() {
    const classes = new Set(), handlers = {}, attrs = {};
    return {handlers, attrs, style: {setProperty(key, value) { this[key] = value; }}, dataset: {},
      classList: {toggle(name, value) { if (value) classes.add(name); else classes.delete(name); }, remove(name) { classes.delete(name); }},
      querySelector: () => null, querySelectorAll: () => [],
      setAttribute(key, value) { attrs[key] = value; },
      addEventListener(event, handler) { handlers[event] = handler; }};
  }
  function scene(long = true) {
    const viewport = node(), prev = node(), next = node(), more = node(), caption = node();
    const content = {scrollHeight: long ? 120 : 20, clientHeight: 40};
    const dots = [node(), node(), node()], position = node(), track = node();
    const videos = [0, 1, 2].map(() => ({pauses: 0, pause() { this.pauses++; }}));
    const first = {naturalWidth: 0, naturalHeight: 0};
    viewport.children = videos.map((video, i) => ({
      contains: target => i === 0 && target === first,
      querySelector: () => i === 0 ? first : null,
      querySelectorAll: () => [video],
    }));
    viewport.clientWidth = 390;
    viewport.scrollLeft = 0;
    viewport.dataset.knownRatio = 'false';
    caption.querySelector = () => content;
    const map = {'.ig-viewport': viewport, '.ig-prev': prev, '.ig-next': next, '.ig-caption': caption,
      '.ig-more': more, '.ig-position': position, '.ig-dots-track': track};
    const card = {querySelector: key => map[key], querySelectorAll: () => dots};
    api.initInstagramPreview({querySelector: () => card});
    return {viewport, prev, next, more, caption, videos, first, position, content};
  }
  api.instagramPreviewState.index = 0;
  api.instagramPreviewState.captionExpanded = false;
  const s = scene();
  check(s.prev.disabled && !s.next.disabled, 'Carousel boundaries initially');
  check(!s.more.hidden, 'Long caption exposes more');
  s.next.handlers.click();
  check(s.viewport.scrollLeft === 390 && api.instagramPreviewState.index === 1, 'Next selects second slide');
  check(s.videos[0].pauses > 0 && s.viewport.children[0].inert && !s.viewport.children[1].inert, 'Inactive slide pauses and cannot receive focus');
  s.next.handlers.click(); s.next.handlers.click();
  check(api.instagramPreviewState.index === 2 && s.next.disabled, 'No navigation beyond last slide');
  check(s.position.textContent === 'Вложение 3 из 3', 'Accessible position tracks selection');
  let prevented = 0;
  s.viewport.handlers.keydown({target: {}, key: 'ArrowLeft', preventDefault() { prevented++; }});
  check(api.instagramPreviewState.index === 2 && !prevented, 'Video-player keyboard not intercepted');
  s.viewport.handlers.keydown({target: s.viewport, key: 'ArrowLeft', preventDefault() { prevented++; }});
  check(api.instagramPreviewState.index === 1 && prevented === 1, 'Keyboard carousel navigation');
  s.viewport.scrollLeft = 0;
  s.viewport.handlers.scroll();
  check(api.instagramPreviewState.index === 0 && s.prev.disabled, 'Touch/native scroll updates dots');
  s.next.handlers.click();
  s.viewport.clientWidth = 320;
  observers.at(-1).callback();
  check(s.viewport.scrollLeft === 320 && api.instagramPreviewState.index === 1, 'Resize preserves active slide');
  s.first.naturalWidth = 600; s.first.naturalHeight = 900;
  s.viewport.handlers.load({target: s.first});
  check(s.viewport.dataset.knownRatio === 'true' && Number(s.viewport.style['--ig-ratio']) === .8, 'Late first image dimensions learned and fitted to feed');
  s.more.handlers.click();
  check(api.instagramPreviewState.captionExpanded && s.more.hidden && s.more.attrs['aria-expanded'] === 'true', 'More reveals full caption');
  const oldObserver = observers.at(-1);
  api.instagramPreviewState.captionExpanded = false;
  const short = scene(false);
  check(short.more.hidden && oldObserver.disconnected, 'Short captions stay complete; old observer released');
  const lastObserver = observers.at(-1);
  api.initInstagramPreview({querySelector: () => null});
  check(lastObserver.disconnected, 'Leaving Instagram disconnects observer');

  // Preview fixture is Instagram-focused; add the same visual endpoints a saved post gets.
  api.state.tiktok_enabled = true;
  api.state.tiktok_visuals_url = '/preview/test/tiktok-visuals';
  api.state.reels_enabled = true;
  api.state.reels_visuals_url = '/preview/test/reels-visuals';

  const threadPost = {...post, threads_text: 'Текст Threads', media: [
    {type: 'image', source: '/portrait', width: 600, height: 800},
    {type: 'video', source: '/clip', poster: '/poster', width: 1000, height: 700},
    {type: 'image', source: '/tall', width: 720, height: 1280},
  ]};
  html = api.renderThreadsFeed(threadPost);
  check((html.match(/class="th-slide"/g) || []).length === 3, 'Threads retains mixed media order');
  check(html.includes('--th-ratio:0.75') && html.includes('--th-ratio:1.4285714285714286')
    && html.includes('--th-ratio:0.6'), 'Threads uses each media ratio with portrait safety bound');
  check(!html.includes('media-gallery') && !html.includes('thread-line'), 'Threads avoids mosaic and false reply line');
  check(html.indexOf('/portrait') < html.indexOf('/clip') && html.indexOf('/clip') < html.indexOf('/tall'), 'Threads attachment order');
  check(api.renderInstagram({...post, media: [{type: 'video', source: '/clip', poster: '/poster', width: 1080, height: 1920}]})
    .includes('preload="none"'), 'Social video does not preload before play');
  check(api.renderTelegram({...post, media: [{type: 'video', source: '/clip'}]}).includes('preload="metadata"'),
    'Telegram video preload remains unchanged');
  check(api.threadsMediaRatio({width: 0, height: 0}) === null
    && api.threadsMediaRatio({width: 1e308, height: 1e-308}) === null, 'Invalid Threads dimensions fall back safely');
  const learnedSlide = node();
  learnedSlide.dataset.knownRatio = 'false';
  const gallery = node();
  gallery.querySelectorAll = () => [];
  const loadedImage = {naturalWidth: 400, naturalHeight: 800, closest: () => learnedSlide};
  api.initThreadsMedia({querySelectorAll: () => [gallery]});
  gallery.handlers.load({target: loadedImage});
  check(learnedSlide.dataset.knownRatio === 'true' && learnedSlide.style['--th-ratio'] === '0.6',
    'Legacy Threads media learns portrait ratio on load');
  events.click({target: {closest: () => ({dataset: {action: 'preview-network', network: 'telegram'}})}});
  check(api.state.activeNetwork === 'telegram' && backgroundPauses === 1, 'Switching platform pauses players');
  check(root.innerHTML.includes('telegram-bubble') && !root.innerHTML.includes('instagram-shell'), 'Telegram renderer still independent');
  const savedPost = JSON.stringify({...api.state, activeNetwork: null});
  events.click({target: {closest: () => ({dataset: {action: 'preview-network', network: 'tiktok'}})}});
  check(api.state.activeNetwork === 'tiktok' && root.innerHTML.includes('tk-preview'), 'TikTok design tab opens');
  check(JSON.stringify({...api.state, activeNetwork: null}) === savedPost, 'Opening the design tab preserves post data and platform selections');
  check(api.networks.map(network => network.key).join(',') === 'telegram,instagram,threads', 'TikTok is not a publishing target');
  check((root.innerHTML.match(/class="tk-slide"/g) || []).length === 1, 'Design starts with one placeholder until the plan arrives');
  check(!/<(?:img|video)\b/.test(root.innerHTML), 'Design does not load post media');
  for (const platform of ['telegram', 'instagram', 'threads']) {
    check(!root.innerHTML.includes(api.state[platform + '_text']), 'Design does not consume ' + platform + ' text');
  }
  check(/class="tk-create-all"[^>]*disabled/.test(root.innerHTML), 'Whole-series generation remains disabled');
  check(/class="tk-icon-button tk-create-one"[^>]*disabled/.test(root.innerHTML), 'Single-card generation remains disabled');
  check(/class="btn btn-select[^\"]*"[^>]*disabled/.test(root.innerHTML), 'Design cannot be selected for publication');
  events.click({target: {closest: () => ({dataset: {action: 'preview-network', network: 'reels'}})}});
  check(api.state.activeNetwork === 'reels' && root.innerHTML.includes('rl-preview'), 'Reels carousel design tab opens');
  for (const action of ['publish-all', 'fact-check']) {
    events.click({target: {closest: () => ({dataset: {action}})}});
  }
  check(visualRequests.length === 2 && visualRequests.every(item => item.options.method === 'POST'),
    'Opening TikTok and Reels requests their visual plans');
  check(networkRequests === 0, 'Design tab actions do not publish or fact-check');
  check(JSON.stringify({...api.state, activeNetwork: null}) === savedPost, 'Design actions preserve the existing post');
  return {assertions, result: 'passed'};
}

if (typeof require !== 'undefined' && typeof module !== 'undefined' && require.main === module) {
  const {execFileSync} = require('node:child_process');
  const {resolve} = require('node:path');
  const page = execFileSync(resolve(__dirname, '../.venv/bin/python'),
    [resolve(__dirname, 'preview_instagram_fixture.py'), '--html'], {encoding: 'utf8'});
  console.log(testInstagramPreview(page));
}
