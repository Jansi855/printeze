document.addEventListener('DOMContentLoaded', () => {
  const payLink = document.getElementById('pay-with-upi');
  const paymentDetails = document.getElementById('payment-details');
  const copyButton = document.getElementById('copy-upi-id');
  const upiId = document.getElementById('shop-upi-id');
  const status = document.getElementById('copy-upi-status');
  const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent || '')
    || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);

  if (payLink && paymentDetails && isIOS) {
    payLink.addEventListener('click', (event) => {
      event.preventDefault();
      paymentDetails.open = true;
      paymentDetails.scrollIntoView({ block: 'nearest' });
    });
  }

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
