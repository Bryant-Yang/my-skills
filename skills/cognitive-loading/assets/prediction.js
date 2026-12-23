'use strict';

// Keep the controls that define a problem outside the answer form.
window.attachPrediction = function attachPrediction({ inputs, form, output, evaluate, onReset }) {
  const lifetime = new AbortController();
  const listen = (target, type, handler) =>
    target.addEventListener(type, handler, { signal: lifetime.signal });

  function clearFeedback() {
    output.hidden = true;
    output.replaceChildren();
    onReset?.();
  }

  function reset() {
    clearFeedback();
    for (const field of form.querySelectorAll('[name="guess"]')) {
      if (field.type === 'radio' || field.type === 'checkbox') field.checked = false;
      else field.value = '';
    }
  }

  function reveal(answer) {
    const text = evaluate(answer);
    output.textContent = answer === null ? '直接查看，预测未验证。\n' + text : text;
    output.hidden = false;
  }

  for (const type of ['input', 'change']) {
    listen(inputs, type, reset);
    listen(form, type, clearFeedback);
  }
  listen(form, 'reset', event => {
    event.preventDefault();
    reset();
  });
  listen(form, 'submit', event => {
    event.preventDefault();
    const answer = new FormData(form).get('guess');
    if (typeof answer === 'string' && answer.trim()) reveal(answer);
  });
  const skip = form.querySelector('button[type="button"][data-reveal]');
  if (skip) listen(skip, 'click', () => {
    reset();
    reveal(null);
  });

  reset();
  return { reset, destroy() { lifetime.abort(); reset(); } };
};
