// ExportBodyRanges.java — tool evaluation, stock-Ghidra control arm.
//
// The pipeline's ExportDecompJsonl.java records only the minimum and maximum
// address of a function body. A body can consist of several address ranges,
// so byte-level extent comparison needs every range. This script writes them,
// plus the few function flags the REA comparison looks at. It reads the
// program and changes nothing.
//
// Args: <out_jsonl_path>
// One JSON object per function; range ends are INCLUSIVE (Ghidra's
// AddressRange.getMaxAddress), as in ExportDecompJsonl.java.

import ghidra.app.script.GhidraScript;
import ghidra.framework.Application;
import ghidra.program.model.address.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.mem.MemoryBlock;

import com.google.gson.*;

import java.io.*;
import java.nio.charset.StandardCharsets;

public class ExportBodyRanges extends GhidraScript {

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        if (args.length < 1) {
            println("Usage: ExportBodyRanges.java <out_jsonl_path>");
            return;
        }
        File outFile = new File(args[0]);
        outFile.getParentFile().mkdirs();
        Gson gson = new GsonBuilder().disableHtmlEscaping().serializeNulls().create();

        int n = 0;
        try (BufferedWriter w = new BufferedWriter(
                new OutputStreamWriter(new FileOutputStream(outFile), StandardCharsets.UTF_8))) {
            FunctionIterator it = currentProgram.getFunctionManager().getFunctions(true);
            while (it.hasNext() && !monitor.isCancelled()) {
                Function f = it.next();
                Address entry = f.getEntryPoint();
                JsonObject o = new JsonObject();
                o.addProperty("_type", "function");
                o.addProperty("entry_va", entry.getOffset());
                o.addProperty("name", f.getName());
                o.addProperty("symbol_source", f.getSymbol().getSource().toString());
                o.addProperty("is_external", f.isExternal());
                o.addProperty("is_thunk", f.isThunk());
                Function target = f.isThunk() ? f.getThunkedFunction(false) : null;
                if (target != null && !target.isExternal()) {
                    o.addProperty("thunk_target_va", target.getEntryPoint().getOffset());
                } else {
                    o.add("thunk_target_va", JsonNull.INSTANCE);
                }
                o.addProperty("no_return", f.hasNoReturn());
                MemoryBlock mb = currentProgram.getMemory().getBlock(entry);
                if (mb != null) {
                    o.addProperty("block", mb.getName());
                } else {
                    o.add("block", JsonNull.INSTANCE);
                }
                JsonArray ranges = new JsonArray();
                long total = 0;
                AddressSetView body = f.getBody();
                if (body != null) {
                    for (AddressRange r : body) {
                        JsonArray pair = new JsonArray();
                        pair.add(r.getMinAddress().getOffset());
                        pair.add(r.getMaxAddress().getOffset());
                        ranges.add(pair);
                        total += r.getLength();
                    }
                }
                o.add("ranges_inclusive", ranges);
                o.addProperty("total_bytes", total);
                w.write(gson.toJson(o));
                w.newLine();
                n++;
            }
            JsonObject s = new JsonObject();
            s.addProperty("_type", "summary");
            s.addProperty("ghidra_version", Application.getApplicationVersion());
            s.addProperty("java_version", System.getProperty("java.version"));
            s.addProperty("total_functions", n);
            s.addProperty("image_base", currentProgram.getImageBase().getOffset());
            w.write(gson.toJson(s));
            w.newLine();
        }
        println("Wrote " + n + " function bodies to: " + outFile);
    }
}
