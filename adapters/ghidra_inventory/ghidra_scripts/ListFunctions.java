// Lists every non-external function of the current (saved) program. Args: <out jsonl>
// Run in the second headless call, after DiffToolsExport: the BinExport exporter promotes undefined
// code to functions and that change is saved with the program, so this is the inventory the gzf
// (and therefore VT and ghidriff) and BinDiff actually work on.
//@category DiffTools
import java.io.FileWriter;
import java.io.PrintWriter;

import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionIterator;

public class ListFunctions extends GhidraScript {

	@Override
	public void run() throws Exception {
		Address base = currentProgram.getImageBase();
		int n = 0;
		try (PrintWriter w = new PrintWriter(new FileWriter(getScriptArgs()[0]))) {
			FunctionIterator it = currentProgram.getFunctionManager().getFunctions(true);
			while (it.hasNext()) {
				Function f = it.next();
				if (f.isExternal()) {
					continue;
				}
				n++;
				w.printf("{\"rva\": %d, \"size\": %d, \"thunk\": %s, \"source\": \"%s\", \"name_prefix\": \"%s\"}%n",
					f.getEntryPoint().subtract(base), f.getBody().getNumAddresses(),
					f.isThunk() ? "true" : "false", f.getSymbol().getSource().toString(),
					f.getName().replaceAll("[0-9a-fA-F]{6,}.*$", "").replace("\"", "'"));
			}
		}
		println("ListFunctions: " + n);
	}
}
