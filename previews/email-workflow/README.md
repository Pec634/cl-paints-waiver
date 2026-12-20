# CL Paints email workflow preview

This directory contains the full sample-data workflow editor from the private review Site. It is self-contained. It does not use the portal database, payment system, or email provider. Test history and saved demo rules are kept in the browser's session only. Site hosting metadata is intentionally excluded.

Serve this directory as a separate static site, not as part of the Flask portal. For local review, from this directory run `python -m http.server 4173 --bind 127.0.0.1`, then open `http://127.0.0.1:4173/rules.html`.

The Flask changes elsewhere on this branch are a separate first-pass implementation of single-event enquiry and booking request emails. They are not connected to this preview's broader event catalogue, AND/OR rules, draggable wireframe, simulated UK-date testing, overlap warnings or test history. Do not treat the branch as production-ready or merge it as the full email workflow. Those features still need server integration and end-to-end tests. No customer emails are sent by the preview.
