// ProbeAnalysisOptions.java — tool evaluation probe (pre-script).
//
// Prints every analysis option whose name contains one of the given words,
// with its current value, and optionally sets options before analysis runs.
//
// Args: <words, comma separated> [<option name>=<value> ...]
// Example: -preScript ProbeAnalysisOptions.java "Exception,Function Start" "GCC Exception Handlers=false"

import ghidra.app.script.GhidraScript;
import ghidra.framework.options.Options;
import ghidra.program.model.listing.Program;

public class ProbeAnalysisOptions extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        String[] words = args.length > 0 ? args[0].split(",") : new String[0];
        Options opts = currentProgram.getOptions(Program.ANALYSIS_PROPERTIES);
        for (int i = 1; i < args.length; i++) {
            int eq = args[i].indexOf('=');
            String name = args[i].substring(0, eq);
            String value = args[i].substring(eq + 1);
            if (opts.getObject(name, null) instanceof Boolean) {
                opts.setBoolean(name, Boolean.parseBoolean(value));
            } else {
                opts.setString(name, value);
            }
            println("OPTION-SET " + name + " = " + value);
        }
        for (String name : opts.getOptionNames()) {
            for (String w : words) {
                if (name.toLowerCase().contains(w.toLowerCase())) {
                    println("OPTION " + name + " = " + opts.getObject(name, null));
                    break;
                }
            }
        }
    }
}
