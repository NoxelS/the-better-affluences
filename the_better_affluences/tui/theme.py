"""Compact terminal palette and layouts."""

CSS = """
Screen { background: #0B0F14; color: #D7E0EA; }
Screen > .body { height: 1fr; padding: 1 2; }
.header { height: 1; padding: 0 1; background: #111923; color: #5B8CFF; text-style: bold; }
.subtitle { height: auto; margin-bottom: 1; color: #8493A5; }
Footer { background: #111923; }
FooterKey > .footer-key--key { background: #5B8CFF; color: #0B0F14; }
Input, Button, OptionList, SelectionList { border: solid #25364A; background: #111923; }
Input:focus, Button:focus, OptionList:focus, SelectionList:focus { border: solid #56D4DD; }
Input { margin-bottom: 0; }
Select { height: 3; border: none; background: #111923; }
Select > SelectCurrent { border: solid #25364A; background: #111923; }
Select:focus > SelectCurrent { border: solid #56D4DD; }
Button { min-width: 12; margin-right: 1; }
.error { height: auto; color: #F07178; margin-top: 1; }
.actions { height: 3; margin-top: 1; }
.loading-body { align: center middle; height: 1fr; }
.boot-centered { width: 100%; height: auto; align: center middle; }
#banner { width: 100%; height: auto; text-align: center; }
#load-status, #boot-status { height: 2; width: 100%; text-align: center; color: #56D4DD; }
LoadingIndicator { height: 1; max-width: 24; }
#email { width: 48; max-width: 90%; text-align: center; }
#startup-date { width: 24; text-align: center; }
#startup-date-label, BootScreen #date-error { width: 100%; text-align: center; }
#start-rooms { margin: 1 0 0 0; }
#email-error { width: 100%; text-align: center; }
#email-error:empty { display: none; }
#boot-error, #load-error { width: 100%; text-align: center; }
#boot-actions, #load-actions { align: center middle; height: 3; }
#days { height: 9; margin-bottom: 1; }
#custom-date { width: 24; }
.field-label { height: 1; color: #8493A5; }
#start { width: 100%; }
#duration { width: 32; max-width: 100%; margin-bottom: 0; }
#end-time { height: 1; color: #8FE3BF; margin-bottom: 1; }
#search-layout { height: 1fr; }
SearchScreen > .body { padding: 0 2; }
#search-form { width: 36; height: 1fr; border: round #25364A; padding: 0 1; background: #0E151E; }
#search-fields { height: 1fr; scrollbar-size: 1 1; }
.section-title { height: 1; margin: 0; color: #56D4DD; text-style: bold; }
.field-row { height: 4; }
.field-cell { width: 1fr; height: 4; margin-right: 1; }
.field-cell:last-child { margin-right: 0; }
.form-hint { height: auto; margin-top: 1; color: #8493A5; }
#libraries { width: 100%; margin-bottom: 0; }
#hopping-scope { margin-bottom: 0; }
#search-advanced { padding: 0; margin-top: 1; background: #111923; border: none; }
#search-advanced Contents { padding: 0 1; }
#search-actions { height: 3; margin-top: 0; }
#submit-search { width: 100%; margin-right: 0; background: #56D4DD; color: #0B0F14; border: none; text-style: bold; }
#submit-search:focus { background: #8FE3BF; }
#search-overview { width: 1fr; height: 1fr; margin-left: 2; border-left: solid #25364A; padding-left: 1; }
#overview-summary { height: auto; margin-bottom: 1; }
#overview-table { height: 1fr; background: #0B0F14; }
#search-layout.compact { layout: vertical; overflow-y: auto; }
#search-layout.compact #search-form { width: 100%; height: 100%; min-height: 14; }
#search-layout.compact #search-overview { width: 100%; height: 18; margin-left: 0; margin-top: 1; }
#search-status { height: auto; color: #56D4DD; display: none; }
#search-error { display: none; }
#result-filter { display: none; }
#result-table { height: 1fr; background: #0B0F14; }
DataTable > .datatable--header { background: #111923; color: #8493A5; }
DataTable > .datatable--cursor { background: #223C64; color: #FFFFFF; text-style: bold; }
#result-status { height: auto; min-height: 2; color: #56D4DD; }
#result-content { height: 1fr; layout: vertical; }
#preview { height: 7; color: #D7E0EA; border-top: solid #25364A; padding: 0 1; background: #0E151E; overflow-y: auto; }
#result-content.wide { layout: horizontal; }
#result-content.wide #result-table { width: 1fr; }
#result-content.wide #preview { width: 40; height: 1fr; margin-left: 2; border: round #25364A; padding: 1; }
ModalScreen { align: center middle; background: #000000 65%; }
.dialog { width: 70; max-width: 95%; height: 80%; max-height: 32; border: solid #56D4DD; background: #111923; padding: 1 2; }
.dialog-title { height: 2; color: #56D4DD; text-style: bold; }
#detail-scroll { height: 1fr; min-height: 3; }
#detail-text { height: auto; }
#library-list { height: 1fr; min-height: 3; }
#small-terminal { dock: top; height: 1; background: #E5B567; color: #0B0F14; display: none; }
"""
