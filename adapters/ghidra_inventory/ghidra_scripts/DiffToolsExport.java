// Post-analysis export for the diff-tool evaluation (analyst side only).
// Args: <out_dir>
// Writes into <out_dir>:
//   functions.jsonl  one line per function Ghidra created (entry RVA, body size, thunk flag, name source)
//   program.BinExport  BinExport v2 protobuf (google/binexport Ghidra extension), input for BinDiff
//   summary.json     counts
//@category DiffTools
import java.io.File;
import java.io.FileWriter;
import java.io.PrintWriter;

import com.google.security.binexport.BinExportExporter;

import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionIterator;

public class DiffToolsExport extends GhidraScript {

	@Override
	public void run() throws Exception {
		String[] args = getScriptArgs();
		File out = new File(args[0]);
		out.mkdirs();
		Address base = currentProgram.getImageBase();
		int n = 0, thunks = 0, external = 0;
		try (PrintWriter w = new PrintWriter(new FileWriter(new File(out, "functions.jsonl")))) {
			FunctionIterator it = currentProgram.getFunctionManager().getFunctions(true);
			while (it.hasNext()) {
				Function f = it.next();
				if (f.isExternal()) {
					external++;
					continue;
				}
				n++;
				if (f.isThunk()) {
					thunks++;
				}
				long rva = f.getEntryPoint().subtract(base);
				w.printf("{\"rva\": %d, \"size\": %d, \"thunk\": %s, \"source\": \"%s\", \"default_name\": %s}%n",
					rva, f.getBody().getNumAddresses(), f.isThunk() ? "true" : "false",
					f.getSymbol().getSource().toString(),
					f.getName().startsWith("FUN_") ? "true" : "false");
			}
		}
		long t0 = System.currentTimeMillis();
		if (!new BinExportExporter().export(new File(out, "program.BinExport"), currentProgram, null, monitor)) {
			throw new RuntimeException("BinExport export failed");
		}
		long t1 = System.currentTimeMillis();
		long t2 = t1; // the gzf is written by ExportGzf.java in a second headless call (see analyze.sh)
		try (PrintWriter w = new PrintWriter(new FileWriter(new File(out, "summary.json")))) {
			w.printf("{\"functions\": %d, \"thunks\": %d, \"external\": %d, \"image_base\": %d, " +
				"\"binexport_ms\": %d, \"gzf_ms\": %d, \"program\": \"%s\"}%n",
				n, thunks, external, base.getOffset(), t1 - t0, t2 - t1, currentProgram.getName());
		}
		println("DiffToolsExport: " + n + " functions (" + thunks + " thunks) exported to " + out);
	}
}
