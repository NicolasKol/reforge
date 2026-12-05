// Dumps every match of a saved Version Tracking session (all correlators, every status).
// Args: <session_name> <out_jsonl>
// Addresses are written as RVAs of their own program (source = older, destination = newer).
//@category DiffTools
import java.io.FileWriter;
import java.io.PrintWriter;

import ghidra.app.script.GhidraScript;
import ghidra.feature.vt.api.main.*;
import ghidra.framework.model.DomainFile;

public class DumpVTSession extends GhidraScript {

	@Override
	public void run() throws Exception {
		String[] args = getScriptArgs();
		DomainFile df = state.getProject().getProjectData().getRootFolder().getFile(args[0]);
		// end the script's transaction on the destination program first, or the session (which opens
		// that program too) reports it busy; then open the saved session
		end(true);
		VTSession session = (VTSession) df.getDomainObject(this, false, false, monitor);
		try (PrintWriter w = new PrintWriter(new FileWriter(args[1]))) {
			long sb = session.getSourceProgram().getImageBase().getOffset();
			long db = session.getDestinationProgram().getImageBase().getOffset();
			int setIndex = 0;
			for (VTMatchSet ms : session.getMatchSets()) {
				String corr = ms.getProgramCorrelatorInfo().getName();
				for (VTMatch m : ms.getMatches()) {
					VTAssociation a = m.getAssociation();
					w.printf("{\"set\": %d, \"correlator\": \"%s\", \"type\": \"%s\", \"status\": \"%s\", " +
						"\"src\": %d, \"dst\": %d, \"sim\": %s, \"conf\": %s, \"src_len\": %d, \"dst_len\": %d}%n",
						setIndex, corr.replace("\"", "'"), a.getType(), a.getStatus(),
						a.getSourceAddress().getOffset() - sb, a.getDestinationAddress().getOffset() - db,
						m.getSimilarityScore() == null ? "null" : Double.toString(m.getSimilarityScore().getScore()),
						m.getConfidenceScore() == null ? "null" : Double.toString(m.getConfidenceScore().getScore()),
						m.getSourceLength(), m.getDestinationLength());
				}
				setIndex++;
			}
		}
		finally {
			session.release(this);
		}
		println("DumpVTSession: wrote " + args[1]);
	}
}
