// Pre-script: turns off the PDB analyzers so no debug symbols can enter the analysis even by
// accident (the lab rule: stripped executables in, nothing else). In the container the PDB path
// named in the debug directory does not exist and there is no network, so this is belt and braces.
// Every other analysis option stays at Ghidra 12.0.3's default.
//@category DiffTools
import java.util.Map;

import ghidra.app.script.GhidraScript;

public class DisablePdbAnalyzers extends GhidraScript {

	@Override
	public void run() throws Exception {
		Map<String, String> opts = getCurrentAnalysisOptionsAndValues(currentProgram);
		for (String k : opts.keySet()) {
			if (k.equals("PDB Universal") || k.equals("PDB MSDIA")) {
				setAnalysisOption(currentProgram, k, "false");
				println("DisablePdbAnalyzers: " + k + " = false");
			}
		}
	}
}
