use buildanywhere::*;
use eframe::egui;
use std::{
    path::PathBuf,
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc, Arc,
    },
    thread,
};
struct App {
    project: String,
    exe: String,
    args: String,
    trust: bool,
    offline: bool,
    scenarios: [bool; 4],
    excludes: String,
    timeout: f64,
    mib: u64,
    report_path: String,
    status: String,
    rows: Vec<ResultRow>,
    report: Option<Report>,
    worker: Option<(
        Arc<AtomicBool>,
        mpsc::Receiver<Event>,
        thread::JoinHandle<()>,
    )>,
}
enum Event {
    Row(ResultRow),
    Done(Result<Report, String>),
}
impl Default for App {
    fn default() -> Self {
        Self {
            project: String::new(),
            exe: String::new(),
            args: String::new(),
            trust: false,
            offline: false,
            scenarios: [true; 4],
            excludes: String::new(),
            timeout: 120.,
            mib: 2048,
            report_path: String::new(),
            status: "Select reviewed source and command.".into(),
            rows: vec![],
            report: None,
            worker: None,
        }
    }
}
impl Drop for App {
    fn drop(&mut self) {
        if let Some((c, _, h)) = self.worker.take() {
            c.store(true, Ordering::Relaxed);
            let _ = h.join();
        }
    }
}
impl eframe::App for App {
    fn update(&mut self, ctx: &egui::Context, _: &mut eframe::Frame) {
        let mut done = false;
        if let Some((_, rx, _)) = &self.worker {
            while let Ok(ev) = rx.try_recv() {
                match ev {
                    Event::Row(r) => {
                        if let Some(old) = self.rows.iter_mut().find(|x| x.scenario == r.scenario) {
                            *old = r
                        } else {
                            self.rows.push(r)
                        }
                    }
                    Event::Done(r) => {
                        done = true;
                        match r {
                            Ok(r) => {
                                self.status = format!(
                                    "Finished: {} / {} passed",
                                    r.results.iter().filter(|x| x.status == "pass").count(),
                                    r.results.len()
                                );
                                self.report = Some(r)
                            }
                            Err(e) => self.status = e,
                        }
                    }
                }
            }
        }
        if done {
            if let Some((_, _, h)) = self.worker.take() {
                let _ = h.join();
            }
        }
        egui::CentralPanel::default().show(ctx,|ui|{ui.heading("BUILD / ANYWHERE");ui.label("Portability check | Native 0.2 · NOT a security sandbox");ui.separator();ui.colored_label(egui::Color32::LIGHT_RED,"Only trusted code. Commands retain normal OS access; detached processes may escape timeout.");
 ui.add_enabled_ui(self.worker.is_none(),|ui|{ui.label("Source folder");ui.text_edit_singleline(&mut self.project);ui.label("Executable");ui.text_edit_singleline(&mut self.exe);ui.label("Arguments · one per line");ui.text_edit_multiline(&mut self.args);ui.horizontal_wrapped(|ui|for(i,(name,_))in SCENARIOS.iter().enumerate(){ui.checkbox(&mut self.scenarios[i],*name);});ui.horizontal(|ui|{ui.label("Timeout (sec)");ui.add(egui::DragValue::new(&mut self.timeout).range(0.1..=86400.));ui.label("Copy MiB");ui.add(egui::DragValue::new(&mut self.mib).range(1..=65536));});ui.label("Extra excluded names · comma separated");ui.text_edit_singleline(&mut self.excludes);ui.checkbox(&mut self.offline,"Require verified Linux network namespace");ui.checkbox(&mut self.trust,"I trust the source and build command");if ui.add_enabled(self.trust&&!self.project.trim().is_empty()&&!self.exe.trim().is_empty()&&self.scenarios.iter().any(|&x|x),egui::Button::new("Run scenarios")).clicked(){let mut command=vec![self.exe.clone()];command.extend(self.args.lines().map(str::to_owned));let o=Options{source:self.project.clone().into(),command,trust:true,scenarios:SCENARIOS.iter().enumerate().filter(|(i,_)|self.scenarios[*i]).map(|(_,x)|x.0.to_owned()).collect(),excludes:self.excludes.split(',').map(str::trim).filter(|x|!x.is_empty()).map(str::to_owned).collect(),timeout:self.timeout,max_copy_mib:self.mib,offline:self.offline,..Options::default()};let c=Arc::new(AtomicBool::new(false));let cc=c.clone();let(tx,rx)=mpsc::channel();let h=thread::spawn(move||{let r=run(&o,&cc,|r|{let _=tx.send(Event::Row(r.clone()));});let _=tx.send(Event::Done(r));});self.worker=Some((c,rx,h));self.rows.clear();self.report=None;self.status="Running…".into();self.trust=false;}
 });if let Some((c,_,_))=&self.worker{if ui.button("Cancel").clicked(){c.store(true,Ordering::Relaxed);}ctx.request_repaint_after(std::time::Duration::from_millis(80));}
 ui.separator();ui.label(&self.status);egui::ScrollArea::vertical().max_height(280.).show(ui,|ui|for r in &self.rows{ui.collapsing(format!("{} / {} / {:.2}s",r.scenario,r.status,r.elapsed_seconds),|ui|{if let Some(e)=&r.error{ui.label(e);}ui.label(&r.output_tail);});});
 ui.label("Optional JSON report · may contain confidential build output");ui.text_edit_singleline(&mut self.report_path);if ui.add_enabled(self.report.is_some()&&!self.report_path.is_empty(),egui::Button::new("Save new report")).clicked(){self.status=save(&PathBuf::from(&self.report_path),self.report.as_ref().unwrap()).map(|_|"Saved".into()).unwrap_or_else(|e|e);}
 });
    }
}
pub fn start() -> eframe::Result {
    eframe::run_native(
        "BuildAnywhere",
        eframe::NativeOptions {
            viewport: egui::ViewportBuilder::default().with_inner_size([850., 720.]),
            ..Default::default()
        },
        Box::new(|_| Ok(Box::new(App::default()))),
    )
}
