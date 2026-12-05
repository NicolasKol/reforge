// The second, more aggressive Auto Version Tracking configuration, fixed before any graded run
// (see ../CONFIG.md). Copy of Ghidra's SetAutoVersionTrackingOptionsScript with these changes:
//   function / duplicate-function minimum length 10 -> 5
//   reference correlators: minimum score 0.95 -> 0.5, minimum confidence option 10.0 -> 1.0
//   implied matches: minimum votes 2 -> 1 (maximum conflicts stays 0)
//@category DiffTools
import ghidra.app.script.GhidraScript;
import ghidra.feature.vt.gui.util.VTOptionDefines;
import ghidra.features.base.values.GhidraValuesMap;

public class SetAggressiveVTOptions extends GhidraScript {

	@Override
	public void run() throws Exception {
		GhidraValuesMap o = new GhidraValuesMap();
		o.defineBoolean(VTOptionDefines.CREATE_IMPLIED_MATCHES_OPTION_TEXT, true);
		o.defineBoolean(VTOptionDefines.RUN_EXACT_SYMBOL_OPTION_TEXT, true);
		o.defineBoolean(VTOptionDefines.RUN_EXACT_DATA_OPTION_TEXT, true);
		o.defineBoolean(VTOptionDefines.RUN_EXACT_FUNCTION_BYTES_OPTION_TEXT, true);
		o.defineBoolean(VTOptionDefines.RUN_EXACT_FUNCTION_INST_OPTION_TEXT, true);
		o.defineBoolean(VTOptionDefines.RUN_DUPE_FUNCTION_OPTION_TEXT, true);
		o.defineBoolean(VTOptionDefines.RUN_REF_CORRELATORS_OPTION_TEXT, true);
		o.defineInt(VTOptionDefines.DATA_CORRELATOR_MIN_LEN_OPTION_TEXT, 5);
		o.defineInt(VTOptionDefines.SYMBOL_CORRELATOR_MIN_LEN_OPTION_TEXT, 3);
		o.defineInt(VTOptionDefines.FUNCTION_CORRELATOR_MIN_LEN_OPTION_TEXT, 5);
		o.defineInt(VTOptionDefines.DUPE_FUNCTION_CORRELATOR_MIN_LEN_OPTION_TEXT, 5);
		o.defineBoolean(VTOptionDefines.APPLY_IMPLIED_MATCHES_OPTION_TEXT, true);
		o.defineInt(VTOptionDefines.MIN_VOTES_OPTION_TEXT, 1);
		o.defineInt(VTOptionDefines.MAX_CONFLICTS_OPTION_TEXT, 0);
		o.defineDouble(VTOptionDefines.REF_CORRELATOR_MIN_SCORE_OPTION_TEXT, 0.5);
		o.defineDouble(VTOptionDefines.REF_CORRELATOR_MIN_CONF_OPTION_TEXT, 1.0);
		state.addEnvironmentVar("autoVTOptionsMap", o);
	}
}
