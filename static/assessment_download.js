const button = document.querySelector('#downloadPdf');
const status = document.querySelector('#downloadStatus');
const token = window.location.hash.slice(1);

if (!/^[A-Za-z0-9_-]{43}$/.test(token)) {
  status.textContent = 'Open the complete download link to get your PDF.';
} else {
  button.disabled = false;
  button.addEventListener('click', async () => {
    button.disabled = true;
    status.textContent = 'Downloading…';
    try {
      const response = await fetch(window.location.pathname, {
        method: 'POST', body: token, cache: 'no-store', referrerPolicy: 'no-referrer',
      });
      if (response.status === 410) {
        status.textContent = 'This link has expired or was already used. Request a new PDF.';
        return;
      }
      if (!response.ok || response.headers.get('content-type') !== 'application/pdf') {
        throw new Error('PDF unavailable');
      }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = 'FaFO-assessment.pdf';
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      history.replaceState(null, '', window.location.pathname + window.location.search);
      status.textContent = 'Download started. This link can’t be used again.';
    } catch {
      status.textContent = 'Couldn’t finish the download. Try again or request a new PDF.';
      button.disabled = false;
    }
  });
}
