/* Exact status labels only. A word such as "paid" inside "unpaid" is
   not confirmation. Provider acceptance is not delivery. */
(function (root) {
  const groups = {
    danger: ['declined','cancelled','canceled','overdue','expired','invalid','failed','failed / not sent','issue reported','delivery failed','not valid','access disabled','payment failed','not sent','rejected','error','unavailable'],
    warning: ['under review','awaiting payment','pending','awaiting confirmation','pending payment','deposit due','balance due','due','expiring','closing soon','unpaid','not paid','partially paid','part paid','incomplete','awaiting response','queued','sending','sending / outcome not recorded','sending or awaiting confirmation','needs review','awaiting review','checklist incomplete','checklist unpublished','not recorded','retry available','check the outcome in resend','refunded'],
    success: ['accepted','open','paid','paid in full','valid','completed','complete','confirmed','ready','active','delivered','verified','available','assigned','checklist complete'],
    info: ['accepted for sending','scheduled','upcoming','in progress','ready for collection','shipped'],
  };
  const statuses = new Map(Object.entries(groups).flatMap(([tone, labels]) => labels.map(label => [label, tone])));
  function adminStatusTone(value) {
    const label = String(value || '').trim().toLowerCase().replace(/\s+/g, ' ');
    // Event tags include an explicit event type before the status.
    const status = label.replace(/^(?:public event|private event)\s*·\s*/, '');
    return statuses.get(status) || 'neutral';
  }
  if (typeof module === 'object' && module.exports) module.exports = adminStatusTone;
  else root.CLAdminStatusTone = adminStatusTone;
})(typeof window !== 'undefined' ? window : globalThis);
