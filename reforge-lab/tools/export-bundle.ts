/**
 * CLI entry: export every dataset in datasets.config.json to <out-dir>/<id>.json
 * and rewrite <out-dir>/index.json. All logic lives in tools/cli.ts.
 *
 *   node tools/export-bundle.ts [--config <file>] [--only <id>] [--out-dir <dir>]
 *                               [--artifact-root <dir>]   (overrides the config, with --only)
 *
 * Exit codes: 0 everything exported; 1 the export failed; 2 at least one
 * configured dataset was skipped because its replay overlay is missing.
 */

import { runExport } from './cli.ts';

process.exitCode = runExport(process.argv.slice(2));
