// ZT Copy AE - in-AE listener (MIT). https://github.com/ktide1/ZT-Copy-AE
// Lives in After Effects' Scripts/Startup folder. Every 100 ms (only while AE is idle)
// it runs paste jobs that zt_copy_ae.py drops into %TEMP%/zt_copy_ae/jobs, and writes
// a heartbeat so the app knows it can skip launching AfterFX.exe.
(function () {
    if ($.global.__ztCopyAETask) return;                   // already running in this session
    var dir = new Folder(Folder.temp.fsName + "/zt_copy_ae/jobs");
    if (!dir.exists) { new Folder(Folder.temp.fsName + "/zt_copy_ae").create(); dir.create(); }
    var hb = new File(dir.fsName + "/heartbeat.txt");
    var lastBeat = 0;

    $.global.__ztCopyAETick = function () {
        try {
            var now = new Date().getTime();
            if (now - lastBeat > 1000) {                    // heartbeat once a second
                hb.open("w"); hb.write(String(now)); hb.close();
                lastBeat = now;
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
    $.global.__ztCopyAETask = app.scheduleTask("$.global.__ztCopyAETick()", 100, true);
})();
