/* Run with node tests/test_album_layout.js, or concatenate with album_layout.js
 * and call testAlbumLayout() in any JavaScript runtime. No DOM dependencies. */
function testAlbumLayout() {
  let assertions = 0;
  const check = (ok, message) => { assertions++; if (!ok) throw Error(message); };
  function validate(ratios) {
    const layout = telegramAlbumLayout(ratios);
    check(layout.items.length === ratios.length, 'Every attachment is retained');
    layout.items.forEach((box, index) => {
      check(Object.values(box).every(Number.isFinite), 'Finite coordinates');
      check(box.x >= 0 && box.y >= 0 && box.width > 0 && box.height > 0, 'Positive geometry');
      check(box.x + box.width <= layout.width && box.y + box.height <= layout.height, 'Within bounds');
      for (const other of layout.items.slice(index + 1)) {
        const overlap = box.x < other.x + other.width && other.x < box.x + box.width
          && box.y < other.y + other.height && other.y < box.y + box.height;
        check(!overlap, 'No overlapping tiles');
      }
    });
    return layout.items;
  }
  let boxes = validate([1, 1]);
  check(boxes[0].y === boxes[1].y && boxes[1].x > 0, 'Two squares side by side');
  boxes = validate([1.6, 1.6]);
  check(boxes[0].x === boxes[1].x && boxes[1].y > 0, 'Two wide images stacked');
  boxes = validate([.7, 1, 1]);
  check(boxes[0].y === 0 && boxes[1].y === 0 && boxes[2].y > 0, 'Three: first portrait on left');
  check(boxes[1].x === boxes[2].x && boxes[0].height > boxes[1].height, 'Two tiles stacked on right');
  boxes = validate([1.5, 1, 1]);
  check(boxes[0].width === 420 && boxes[1].y === boxes[2].y, 'Three: first landscape on top');
  boxes = validate([1.5, 1, 1, 1]);
  check(boxes[1].y === boxes[2].y && boxes[2].y === boxes[3].y, 'Four: top plus three below');
  boxes = validate([.7, 1, 1, 1]);
  check(boxes[1].x === boxes[2].x && boxes[2].x === boxes[3].x, 'Four: left plus three on right');
  const rows = items => [...new Set(items.map(item => item.y))].map(y => items.filter(item => item.y === y).length);
  check(JSON.stringify(rows(validate(Array(5).fill(.75)))) === '[2,3]', 'Five portraits: 2+3');
  for (let count = 2; count <= 9; count++) {
    for (const ratio of [.5, .75, 1, 1.5, 1.9, 3]) validate(Array(count).fill(ratio));
    validate(Array.from({length:count}, (_, i) => [.55, 1.8, 1, .8][i % 4]));
  }
  validate([1.5, .1, .1, 2]);
  validate([0, NaN, Infinity]);
  validate(Array(15).fill(.75));
  // Deterministic fuzz cases protect all counts against gaps/negative dimensions.
  let seed = 12345;
  for (let i = 0; i < 1000; i++) {
    const ratios = Array.from({length:2 + i % 8}, () => {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      return .1 + (seed / 4294967296) * 4;
    });
    validate(ratios);
  }
  return assertions;
}
if (typeof require !== 'undefined' && typeof module !== 'undefined' && require.main === module) {
  const fs = require('fs');
  const path = require('path');
  const source = fs.readFileSync(path.join(__dirname, '../Meta/album_layout.js'), 'utf8');
  const run = new Function(source + '\nreturn (' + testAlbumLayout.toString() + ')();');
  console.log('Album layout assertions passed:', run());
}
