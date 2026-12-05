/* Scripted player. Protocol: the runner sends {"id":n,"op":"...",...}; the script
 * performs it in deity mode and answers {"ack":n,"tick":t,"date":d,"ok":bool,"res":...}.
 * With "pause":1 the script pauses the game in the same tick, after the action. */
class OutcomePlayer extends GSController {
	adv_id = null;      /* pending advance: message id */
	adv_date = 0;       /* ... until this date */
	adv_tick = 0;       /* ... or this script tick */
	constructor() {}
}

function OutcomePlayer::Reply(id, ok, res) {
	GSAdmin.Send({ack = id, tick = GSController.GetTick(), date = GSDate.GetCurrentDate(),
	              paused = GSGame.IsPaused() ? 1 : 0, ok = ok ? 1 : 0, res = res});
}

function OutcomePlayer::Do(m) {
	local op = m.op;
	if (op == "hello")   return [true, "ready"];
	if (op == "noop")    return [true, 0];
	if (op == "pause")   return [GSGame.Pause(), 0];
	if (op == "unpause") return [GSGame.Unpause(), 0];
	if (op == "setting") {
		if (!GSGameSettings.IsValid(m.name)) return [false, "invalid setting"];
		local old = GSGameSettings.GetValue(m.name);
		local ok = GSGameSettings.SetValue(m.name, m.value);
		return [ok, old];
	}
	if (op == "found_town") {
		local t = GSMap.GetTileIndex(m.x, m.y);
		local ok = GSTown.FoundTown(t, m.size, m.city == 1, m.layout, null);
		return [ok, ok ? GSTile.GetTownAuthority(t) : GSError.GetLastErrorString()];
	}
	if (op == "sign") {
		local id = GSSign.BuildSign(GSMap.GetTileIndex(m.x, m.y), m.text);
		return [GSSign.IsValidSign(id), id];
	}
	if (op == "remove_sign") return [GSSign.RemoveSign(m.sign), 0];
	if (op == "town_growth") {
		local old = GSTown.GetGrowthRate(m.town);
		return [GSTown.SetGrowthRate(m.town, m.days), old];
	}
	if (op == "town_text")   return [GSTown.SetText(m.town, m.text), 0];
	if (op == "industry") {
		local ok = GSIndustryType.BuildIndustry(m.type, GSMap.GetTileIndex(m.x, m.y));
		return [ok, ok ? 0 : GSError.GetLastErrorString()];
	}
	if (op == "advance") {
		/* lockstep time: unpause, run until the date (or script tick) is reached, pause, then reply */
		this.adv_id = ("id" in m) ? m.id : -1;
		this.adv_date = ("days" in m) ? GSDate.GetCurrentDate() + m.days : 0;
		this.adv_tick = ("ticks" in m) ? GSController.GetTick() + m.ticks : 0;
		GSGame.Unpause();
		return null;
	}
	if (op == "towns") {
		local l = GSTownList(); local r = [];
		foreach (t, _ in l) r.append([t, GSTown.GetPopulation(t), GSTile.GetDistanceManhattanToTile(GSTown.GetLocation(t), 0)]);
		return [true, r];
	}
	if (op == "census") {
		local l = GSTownList(); local h = 0; local p = 0; local n = 0;
		foreach (t, _ in l) { h += GSTown.GetHouseCount(t); p += GSTown.GetPopulation(t); n += 1; }
		return [true, [n, h, p]];
	}
	if (op == "town_info") {
		local t = m.town;
		return [GSTown.IsValidTown(t), [GSTown.GetPopulation(t), GSTown.GetHouseCount(t), GSTown.GetGrowthRate(t), GSMap.GetTileX(GSTown.GetLocation(t)), GSMap.GetTileY(GSTown.GetLocation(t))]];
	}
	return [false, "unknown op " + op];
}

function OutcomePlayer::Start() {
	GSGame.Pause();   /* deterministic start: the game waits, paused, on the script's first tick */
	GSAdmin.Send({hello = 1, tick = GSController.GetTick(), date = GSDate.GetCurrentDate()});
	while (true) {
		while (GSEventController.IsEventWaiting()) {
			local ev = GSEventController.GetNextEvent();
			if (ev == null || ev.GetEventType() != GSEvent.ET_ADMIN_PORT) continue;
			local m = GSEventAdminPort.Convert(ev).GetObject();
			if (m == null || !("op" in m)) { GSAdmin.Send({error = "bad message"}); continue; }
			local id = ("id" in m) ? m.id : -1;
			local r;
			try { r = this.Do(m); } catch (e) { r = [false, "exception: " + e]; }
			if (r == null) continue;  /* reply comes later (advance) */
			if (("pause" in m) && m.pause == 1 && !GSGame.IsPaused()) GSGame.Pause();
			this.Reply(id, r[0], r[1]);
		}
		if (this.adv_id != null) {
			local reached = (this.adv_date > 0 && GSDate.GetCurrentDate() >= this.adv_date) ||
			                (this.adv_tick > 0 && GSController.GetTick() >= this.adv_tick);
			if (reached) {
				GSGame.Pause();
				local id = this.adv_id; this.adv_id = null;
				this.Reply(id, true, "advanced");
			}
		}
		this.Sleep(1);
	}
}
