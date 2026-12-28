// Lets `node --test tests/frontend/` work: Node 22 runs a directory argument as a module.
import('./smoke.test.mjs');
import('./session.test.mjs');
import('./screens.test.mjs');
import('./viewer.test.mjs');
