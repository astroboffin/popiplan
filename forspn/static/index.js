// Filter and sort the cards of the index page.
const cards = Array.from(document.querySelectorAll(".card"));
const grid = document.querySelector(".grid");
const search = document.getElementById("search");
const kind = document.getElementById("kind");
const order = document.getElementById("order");
const count = document.getElementById("count");

function update() {
  const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
  let shown = 0;
  for (const card of cards) {
    const text = card.dataset.text;
    const visible = words.every((w) => text.includes(w)) &&
      (kind.value === "all" || card.dataset[kind.value] === "1");
    card.hidden = !visible;
    shown += visible;
  }
  count.textContent = shown + " of " + cards.length + " nebulae";
}

function sort() {
  const key = order.value;
  if (key === "first" || key === "last") {
    // ISO dates order as text: oldest first by the first observation, newest first by the last
    const sign = key === "first" ? 1 : -1;
    cards.sort((a, b) => sign * a.dataset[key].localeCompare(b.dataset[key]) ||
      a.dataset.name.localeCompare(b.dataset.name));
  } else {
    const numeric = key !== "name";
    cards.sort((a, b) => numeric
      ? Number(b.dataset[key]) - Number(a.dataset[key]) || a.dataset.name.localeCompare(b.dataset.name)
      : a.dataset.name.localeCompare(b.dataset.name, undefined, { numeric: true }));
    if (key === "ra") cards.reverse();
  }
  for (const card of cards) grid.appendChild(card);
}

// The stylesheet centres the large image on its row, which cuts it off for a row at
// the top or bottom edge of the window: move it by what would stick out.
for (const mini of document.querySelectorAll(".mini")) {
  const big = mini.querySelector(".big");
  if (!big) continue;
  mini.addEventListener("mouseenter", () => {
    const row = mini.closest(".card").getBoundingClientRect();
    const centre = row.top + row.height / 2;
    const half = parseFloat(getComputedStyle(big).height) / 2 + 8;
    const shift = Math.max(half - centre, 0) + Math.min(window.innerHeight - half - centre, 0);
    big.style.top = `calc(50% + ${shift}px)`;
  });
}

search.addEventListener("input", update);
kind.addEventListener("change", update);
order.addEventListener("change", sort);
update();
