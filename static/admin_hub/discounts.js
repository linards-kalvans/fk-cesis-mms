(() => {
  const search = document.getElementById("discount-search");
  const input = document.getElementById("discount-filter");
  const choices = document.getElementById("discount-choices");
  const empty = document.getElementById("discount-empty");
  const selected = document.getElementById("discount-selected");
  const rows = [...choices.querySelectorAll(".discount-choice")];
  if (!rows.length) return;

  function searchKey(value) {
    return value.toLocaleLowerCase("lv").normalize("NFD").replace(/\p{M}/gu, "");
  }

  const options = rows.map((row) => ({
    row,
    text: searchKey(row.textContent),
    checkbox: row.querySelector("input"),
  }));
  input.addEventListener("input", () => {
    const terms = searchKey(input.value.trim()).split(/\s+/);
    for (const {row, text} of options) {
      row.hidden = !terms.every((term) => text.includes(term));
    }
    empty.hidden = options.some(({row}) => !row.hidden);
  });
  function reportSelection() {
    const count = options.filter(({checkbox}) => checkbox.checked).length;
    selected.textContent = `Izvēlētie maksājumu plāni · ${count}`;
  }
  choices.addEventListener("change", reportSelection);
  search.hidden = false;
  selected.hidden = false;
  reportSelection();
})();
