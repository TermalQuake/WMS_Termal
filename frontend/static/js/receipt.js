const barcodeInput = document.getElementById("fura-barcode");
const articleInput = document.getElementById("fura-article");
const supplierArticleInput = document.getElementById("fura-supplier-article");
const nameInput = document.getElementById("fura-product-name");

let autoFillInProgress = false;

async function lookupAndFill() {
  if (autoFillInProgress) return;
  const params = new URLSearchParams({
    barcode: barcodeInput.value,
    article: articleInput.value,
    supplier_article: supplierArticleInput.value,
    name: nameInput.value,
  });
  const res = await fetch(`/products/lookup?${params.toString()}`);
  if (!res.ok) return;
  const data = await res.json();
  if (!data.found || !data.item) return;

  autoFillInProgress = true;
  if (!articleInput.value && data.item.article) articleInput.value = data.item.article;
  if (!supplierArticleInput.value && data.item.supplier_article) supplierArticleInput.value = data.item.supplier_article;
  if (!barcodeInput.value && data.item.barcode) barcodeInput.value = data.item.barcode;
  if (!nameInput.value && data.item.name) nameInput.value = data.item.name;
  autoFillInProgress = false;
}

[barcodeInput, articleInput, supplierArticleInput, nameInput].forEach((el) => {
  el.addEventListener("change", lookupAndFill);
  el.addEventListener("blur", lookupAndFill);
});

const pieceLines = document.getElementById("piece-lines");
const addLineBtn = document.getElementById("add-piece-line");
const pieceForm = document.getElementById("piece-order-form");
const pieceLinesJson = document.getElementById("piece-lines-json");

function renderSuggestions(container, items, onSelect) {
  container.innerHTML = "";
  if (!items.length) return;
  items.forEach((item) => {
    const div = document.createElement("div");
    div.className = "suggestion-item";
    div.textContent = `${item.article || "-"} | ${item.supplier_article || "-"} | ${item.name} | ${item.size || "-"}`;
    div.onclick = () => onSelect(item);
    container.appendChild(div);
  });
}

function recalcPieceLine(line) {
  const perBag = parseInt(line.querySelector(".piece-per-bag-input").value, 10) || 0;
  const bags = parseInt(line.querySelector(".piece-bags-input").value, 10) || 0;
  let mult = parseInt(line.querySelector(".piece-multiplicity-input").value, 10) || 1;
  if (mult <= 0) mult = 1;
  const total = perBag * bags;
  const kits = mult > 0 ? Math.floor(total / mult) : 0;
  line.querySelector(".piece-total-pieces").textContent = String(total);
  line.querySelector(".piece-kits-count").textContent = String(kits);
}

function addPieceLine() {
  const line = document.createElement("div");
  line.className = "row-card";
  line.innerHTML = `
      <div class="row-card-layout">

        <div>

      <div class="field-row">
        <label>Артикул (начало)</label>
        <input type="text" class="piece-article-input" placeholder="Например 10044" />
        <div class="suggestions hidden"></div>
      </div>

      <div class="field-row">
        <label>Баркод</label>
        <input type="text" class="piece-barcode-input" placeholder="Скан / ввод баркода" />
      </div>

      <div class="field-row">
        <label>Название</label>
        <input type="text" class="piece-name-input" placeholder="Подставится автоматически" readonly />
      </div>

     <div class="field-row">
       <label>Размер</label>
        <select class="piece-size-select">
         <option value="">Выберите размер</option>
       </select>
     </div>

     </div>

    <div class="right-fields">

      <div class="field-row">
        <label>Шт. в мешке</label>
        <input type="number" min="1" class="piece-per-bag-input" placeholder="Например 125" />
      </div>

     <div class="field-row">
       <label>Кол-во мешков</label>
       <input type="number" min="1" class="piece-bags-input" placeholder="Например 10" />
     </div>

      <div class="field-row">
        <label>Кратность</label>
        <input type="number" min="1" class="piece-multiplicity-input" value="1" placeholder="Например 5" />
     </div>

    </div>

</div>

<div class="calc-row">
  <span class="calc-box">Всего шт: <strong class="piece-total-pieces">0</strong></span>
  <span class="calc-box">Комплектов: <strong class="piece-kits-count">0</strong></span>
</div>

<input type="hidden" class="piece-product-id" />

<div class="line-actions">
  <button type="button" class="btn piece-remove-btn">Удалить позицию</button>
</div>
      `;
  pieceLines.appendChild(line);

  const lineArticleInput = line.querySelector(".piece-article-input");
  const lineBarcodeInput = line.querySelector(".piece-barcode-input");
  const lineNameInput = line.querySelector(".piece-name-input");
  const sizeSelect = line.querySelector(".piece-size-select");
  const productIdInput = line.querySelector(".piece-product-id");
  const suggestions = line.querySelector(".suggestions");
  const removeBtn = line.querySelector(".piece-remove-btn");
  const perBagInput = line.querySelector(".piece-per-bag-input");
  const bagsInput = line.querySelector(".piece-bags-input");
  const multInput = line.querySelector(".piece-multiplicity-input");

  let lastItems = [];
  let currentVariants = [];

  removeBtn.onclick = () => line.remove();
  [perBagInput, bagsInput, multInput].forEach((el) => {
    el.addEventListener("input", () => recalcPieceLine(line));
  });

  lineArticleInput.addEventListener("input", async () => {
    const q = lineArticleInput.value.trim();
    if (q.length < 2) {
      suggestions.classList.add("hidden");
      suggestions.innerHTML = "";
      return;
    }
    const res = await fetch(`/products/search?q=${encodeURIComponent(q)}`);
    const data = await res.json();
    lastItems = data.items || [];
    renderSuggestions(suggestions, lastItems, (selected) => {
      const selectedBase = selected.base_article || selected.article || selected.supplier_article;
      const sameArticleItems = lastItems.filter((i) => {
        const base = i.base_article || i.article || i.supplier_article;
        return base === selectedBase;
      });
      currentVariants = sameArticleItems;
      productIdInput.value = selected.id;
      lineArticleInput.value = selected.article || selected.supplier_article;
      lineBarcodeInput.value = selected.barcode || "";
      lineNameInput.value = selected.name || "";
      sizeSelect.innerHTML = '<option value="">Размер</option>';
      const sizes = [...new Set(sameArticleItems.map((x) => x.size).filter(Boolean))];
      sizes.forEach((size) => {
        const opt = document.createElement("option");
        opt.value = size;
        opt.textContent = size;
        sizeSelect.appendChild(opt);
      });
      if (selected.size) sizeSelect.value = selected.size;
      suggestions.classList.add("hidden");
      suggestions.innerHTML = "";
      recalcPieceLine(line);
    });
    suggestions.classList.toggle("hidden", lastItems.length === 0);
  });

  sizeSelect.addEventListener("change", () => {
    const selectedSize = sizeSelect.value;
    if (!selectedSize || !currentVariants.length) return;
    const variant = currentVariants.find((x) => (x.size || "") === selectedSize);
    if (!variant) return;
    productIdInput.value = variant.id || "";
    if (variant.barcode) lineBarcodeInput.value = variant.barcode;
    if (variant.name) lineNameInput.value = variant.name;
    if (variant.article || variant.supplier_article) {
      lineArticleInput.value = variant.article || variant.supplier_article;
    }
    recalcPieceLine(line);
  });

  lineBarcodeInput.addEventListener("blur", async () => {
    const code = lineBarcodeInput.value.trim();
    if (!code) return;
    const res = await fetch(`/products/lookup?barcode=${encodeURIComponent(code)}`);
    const data = await res.json();
    if (!data.found || !data.item) return;
    lineArticleInput.value = data.item.article || data.item.supplier_article || "";
    lineNameInput.value = data.item.name || "";
    sizeSelect.innerHTML = '<option value="">Размер</option>';
    if (data.item.size) {
      const opt = document.createElement("option");
      opt.value = data.item.size;
      opt.textContent = data.item.size;
      sizeSelect.appendChild(opt);
      sizeSelect.value = data.item.size;
    }
    recalcPieceLine(line);
  });
}

addLineBtn.addEventListener("click", addPieceLine);
addPieceLine();

pieceForm.addEventListener("submit", (e) => {
  const lines = [];
  pieceLines.querySelectorAll(".row-card").forEach((line) => {
    lines.push({
      product_id: line.querySelector(".piece-product-id").value,
      barcode: line.querySelector(".piece-barcode-input").value,
      size: line.querySelector(".piece-size-select").value,
      bags_count: line.querySelector(".piece-bags-input").value,
      pieces_per_bag: line.querySelector(".piece-per-bag-input").value,
      multiplicity: line.querySelector(".piece-multiplicity-input").value,
    });
  });
  pieceLinesJson.value = JSON.stringify(lines);
  if (lines.length === 0) {
    e.preventDefault();
  }
});

const warehouseDeleteForm = document.getElementById("warehouse-delete-form");
if (warehouseDeleteForm) {
  warehouseDeleteForm.addEventListener("submit", (e) => {
    const select = document.getElementById("warehouse-delete-select");
    const name = select?.options[select.selectedIndex]?.text || "склад";
    if (!confirm(`Удалить склад ${name}?`)) {
      e.preventDefault();
    }
  });
}
