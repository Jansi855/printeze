document.addEventListener('DOMContentLoaded', () => {
  const copyButton = document.getElementById('copy-upi-id');
  const upiId = document.getElementById('shop-upi-id');
  const status = document.getElementById('copy-upi-status');
  if (!copyButton || !upiId || !status) return;

  copyButton.addEventListener('click', async () => {
    try {
      if (!navigator.clipboard?.writeText) throw new Error('Clipboard unavailable');
      await navigator.clipboard.writeText(upiId.value);
      status.textContent = 'UPI ID copied.';
    } catch (_error) {
      upiId.focus();
      upiId.select();
      status.textContent = 'Select and copy the UPI ID above.';
    }
  });
});
