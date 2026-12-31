// Native details grouping handles current browsers. This also supports
// older Android WebViews, and affects only the dates inside one tracker.
document.querySelectorAll('.pitch-fee-grid').forEach(grid => {
  grid.addEventListener('toggle', event => {
    const opened = event.target;
    if (!opened.matches('details.pitch-fee-date') || !opened.open) return;
    grid.querySelectorAll('details.pitch-fee-date[open]').forEach(other => {
      if (other !== opened) other.open = false;
    });
  }, true);
});
