// Writes the saved, analysed program as a packed Ghidra file. Args: <out file>
// Runs in a second headless call with -noanalysis, after the import run has saved the analysis.
// DomainFile.packFile packs the saved version (GzfExporter refuses inside a headless script because
// the script's transaction counts as an unsaved change).
//@category DiffTools
import java.io.File;

import ghidra.app.script.GhidraScript;

public class ExportGzf extends GhidraScript {

	@Override
	public void run() throws Exception {
		File f = new File(getScriptArgs()[0]);
		if (currentProgram.getDomainFile().isChanged()) {
			throw new RuntimeException("saved file has unsaved changes; refusing to pack a stale version");
		}
		currentProgram.getDomainFile().packFile(f, monitor);
		println("ExportGzf: wrote " + f + " (" + f.length() + " bytes)");
	}
}
