/* Scripted player for the outcome-side pilot: executes actions sent over the admin port. */
class OutcomePlayer extends GSInfo {
	function GetAuthor()      { return "outcome-side pilot"; }
	function GetName()        { return "OutcomePlayer"; }
	function GetShortName()   { return "OSPL"; }
	function GetDescription() { return "Executes JSON actions from the admin port and reports the tick."; }
	function GetVersion()     { return 1; }
	function GetDate()        { return "2026-11-29"; }
	function CreateInstance() { return "OutcomePlayer"; }
	function GetAPIVersion()  { return "15"; }
	function IsDeveloperOnly(){ return false; }
}
RegisterGS(OutcomePlayer());
