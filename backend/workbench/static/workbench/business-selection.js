(() => {
  document.getElementById('select-clean-price-lines')?.addEventListener('click', () => {
    const available = [...document.querySelectorAll('input[name="member_ids"]:not(:disabled)')];
    available.forEach((input, index) => input.checked = index < 500);
    const feedback = document.getElementById('price-selection-feedback');
    if (feedback) feedback.textContent = `本批选择${Math.min(available.length, 500)}条；更多清单可在本批发布后继续集中提交。`;
  });
})();
