// ZT Copy AE - in-AE listener (MIT). https://github.com/ktide1/ZT-Copy-AE
// Lives in After Effects' Scripts/Startup folder. Every 100 ms (only while AE is idle)
// it runs paste jobs that zt_copy_ae.py drops into %TEMP%/zt_copy_ae/jobs, and writes
// a heartbeat so the app knows it can skip launching AfterFX.exe.
// Safe to run any number of times: if a previous copy is still ticking it does nothing,
// if AE silently dropped the scheduled task it re-registers it.
(function () {
    var now = new Date().getTime();
    if ($.global.__ztCopyAELastTick && now - $.global.__ztCopyAELastTick < 3000) return;   // alive
    if ($.global.__ztCopyAETask) { try { app.cancelTask($.global.__ztCopyAETask); } catch (e) {} }

    var dir = new Folder(Folder.temp.fsName + "/zt_copy_ae/jobs");
    if (!dir.exists) { new Folder(Folder.temp.fsName + "/zt_copy_ae").create(); dir.create(); }
    var hb = new File(dir.fsName + "/heartbeat.txt");
    var lastBeat = 0;

    $.global.__ztCopyAETick = function () {
        var t = new Date().getTime();
        $.global.__ztCopyAELastTick = t;
        try {
            if (t - lastBeat > 1000) {                      // heartbeat once a second
                hb.open("w"); hb.write(String(t)); hb.close();
                lastBeat = t;
            }
            var jobs = dir.getFiles("job_*.jsx");
            if (!jobs.length) return;
            jobs.sort(function (a, b) { return a.name < b.name ? -1 : 1; });
            for (var i = 0; i < jobs.length; i++) {
                var f = jobs[i];
                f.encoding = "UTF-8";
                if (!f.open("r")) continue;
                var src = f.read(); f.close();
                f.remove();
                try { eval(src); } catch (e) { $.writeln("ZT Copy AE job error: " + e); }
            }
        } catch (e) {}
    };
    $.global.__ztCopyAELastTick = now;
    $.global.__ztCopyAETask = app.scheduleTask("$.global.__ztCopyAETick()", 100, true);
})();
