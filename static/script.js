document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('form[data-confirm]').forEach(form => {
    form.addEventListener('submit', event => {
      if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
  });
  const fileInput = document.getElementById('document');
  const fileName = document.getElementById('file-name');
  if (fileInput && fileName) {
    fileInput.addEventListener('change', () => {
      fileName.textContent = fileInput.files.length ? fileInput.files[0].name : 'No file selected';
    });
  }
  document.querySelectorAll('.alert').forEach(alert => {
    window.setTimeout(() => { if (alert.isConnected) alert.classList.add('alert-hide'); }, 6500);
  });
});
