// Pre-script for the labelled config seeded-cdlist (2026-12-03): creates a function at every start listed in a seed
// file, before auto-analysis. The seed is the lab matcher's own front-end function list, made on the host from the
// stripped executable only (seed_cdlist.py: .pdata roots with chained fragments folded into their root, plus cd-toolbox
// gap functions). Chained .pdata fragments are not in the file and are not seeded.
// Args: <seed file: one "rva_hex source" per line> <result json path>
// Steps: disassemble from every seed start (following flow, as auto-analysis would), then create the functions in one
// command (bodies by Ghidra's usual flow rules). Every other analysis option stays at Ghidra 12.0.3's default; the
// usual auto-analysis then runs on top. The result json counts, per seed source, how many starts carry a function
// after this script (the export later shows how many survive analysis).
//@category DiffTools
import java.io.FileWriter;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.ArrayList;
import java.util.List;
import java.util.TreeMap;

import ghidra.app.cmd.disassemble.DisassembleCommand;
import ghidra.app.cmd.function.CreateFunctionCmd;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.address.AddressSet;
import ghidra.program.model.listing.FunctionManager;
import ghidra.program.model.symbol.SourceType;

public class SeedFunctionStarts extends GhidraScript {

	@Override
	public void run() throws Exception {
		String[] a = getScriptArgs();
		if (a.length < 2) {
			throw new IllegalArgumentException("usage: SeedFunctionStarts.java <seed file> <result json>");
		}
		long t0 = System.currentTimeMillis();
		Address base = currentProgram.getImageBase();
		List<Address> addrs = new ArrayList<>();
		List<String> srcs = new ArrayList<>();
		AddressSet starts = new AddressSet();
		int bad = 0;
		for (String line : Files.readAllLines(Paths.get(a[0]))) {
			line = line.trim();
			if (line.isEmpty() || line.startsWith("#")) {
				continue;
			}
			String[] f = line.split("\\s+");
			Address ad = base.add(Long.parseLong(f[0], 16));
			if (currentProgram.getMemory().getBlock(ad) == null || !currentProgram.getMemory().getBlock(ad).isExecute()) {
				bad++;
				continue;
			}
			addrs.add(ad);
			srcs.add(f.length > 1 ? f[1] : "?");
			starts.add(ad);
		}
		FunctionManager fm = currentProgram.getFunctionManager();
		int before = 0;
		for (Address ad : addrs) {
			if (fm.getFunctionAt(ad) != null) {
				before++;
			}
		}
		DisassembleCommand dis = new DisassembleCommand(starts, null, true);
		boolean disOk = dis.applyTo(currentProgram, monitor);
		long t1 = System.currentTimeMillis();
		CreateFunctionCmd cf = new CreateFunctionCmd(starts, SourceType.ANALYSIS);
		boolean cfOk = cf.applyTo(currentProgram, monitor);
		long t2 = System.currentTimeMillis();
		TreeMap<String, int[]> per = new TreeMap<>(); // source -> {seeds, with function, with instruction}
		for (int i = 0; i < addrs.size(); i++) {
			int[] c = per.computeIfAbsent(srcs.get(i), k -> new int[3]);
			c[0]++;
			if (fm.getFunctionAt(addrs.get(i)) != null) {
				c[1]++;
			}
			if (currentProgram.getListing().getInstructionAt(addrs.get(i)) != null) {
				c[2]++;
			}
		}
		StringBuilder sb = new StringBuilder();
		sb.append("{\"seeds\": ").append(addrs.size()).append(", \"not_in_executable_memory\": ").append(bad)
				.append(", \"functions_at_seeds_before\": ").append(before)
				.append(", \"disassemble_ok\": ").append(disOk).append(", \"create_ok\": ").append(cfOk)
				.append(", \"disassemble_ms\": ").append(t1 - t0).append(", \"create_ms\": ").append(t2 - t1)
				.append(", \"functions_total_after\": ").append(fm.getFunctionCount())
				.append(", \"per_source\": {");
		boolean first = true;
		for (String k : per.keySet()) {
			int[] c = per.get(k);
			sb.append(first ? "" : ", ").append("\"").append(k).append("\": {\"seeds\": ").append(c[0])
					.append(", \"with_function\": ").append(c[1]).append(", \"with_instruction\": ").append(c[2])
					.append("}");
			first = false;
		}
		sb.append("}}\n");
		try (FileWriter w = new FileWriter(a[1])) {
			w.write(sb.toString());
		}
		println("SeedFunctionStarts: " + sb.toString().trim());
	}
}
