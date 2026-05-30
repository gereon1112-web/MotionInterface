#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
ADS-MotionBridge (RoboDK Edition)
Übersetzt TwinCAT GEO-Code in Echtzeit-Bewegungen für RoboDK.
Inklusive Thread-Safe ADS Lock!
"""

import pyads
import time
import sys
import logging
import signal
import threading
import queue

# ============================================================
# RoboDK Bibliotheken importieren
# ============================================================
from robodk import robolink, robomath

# ============================================================
# Konfiguration
# ============================================================
_VERSION = "RoboDK-Bridge-2.2-ThreadSafe"

AMS_NET_ID = '127.0.0.1.1.1'
ADS_PORT = 851

GVL = 'GVL_HexaBridge' 
ADS_VAR = {
    'command': f'{GVL}.sCommand',
    'parameter': f'{GVL}.sParameter',
    'execute': f'{GVL}.bExecute',
    'command_sent': f'{GVL}.bCommandSent',
    'busy': f'{GVL}.bBusy',
    'done': f'{GVL}.bDone',
    'error': f'{GVL}.bError',
    'error_code': f'{GVL}.nErrorCode',
    'error_msg': f'{GVL}.sErrorMsg',
    'result': f'{GVL}.sResult',
    'connected': f'{GVL}.bHexConnected',
    'bridge_running': f'{GVL}.bBridgeRunning',
    'geo_line_str': f'{GVL}.sGeoLine',
    'geo_block_str': f'{GVL}.sGeoBlock',
    'prog_line': f'{GVL}.sProgLine',
    'prog_line_ready': f'{GVL}.bProgLineReady',
    'prog_line_saved': f'{GVL}.bProgLineSaved',
    'prog_line_exec': f'{GVL}.bProgLineExecution',
}

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%H:%M:%S',
    handlers=[logging.StreamHandler(sys.stdout)]
)
log = logging.getLogger('RoboDK-Bridge')

# ============================================================
# Simulator-Klasse
# ============================================================
class AdsRoboDKBridge:
    def __init__(self):
        self.plc = None
        self.running = False
        self._ads_connected = False
        
        # ---> NEU: Threading Lock für pyads <---
        self.ads_lock = threading.Lock()
        
        # RoboDK Variablen
        self.RDK = None
        self.robot = None
        
        # Puffer Variablen
        self._prog_line_thread = None
        self._prog_line_buffer = []
        
        # Motion Worker Variablen
        self._motion_queue = queue.Queue()
        self._motion_thread = None

        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

    def _signal_handler(self, signum, frame):
        log.info("\n>>> Beenden angefordert (CTRL+C) <<<")
        self.running = False

    def robodk_connect(self):
        log.info("Suche RoboDK Instanz...")
        try:
            self.RDK = robolink.Robolink()
            self.robot = self.RDK.Item('', robolink.ITEM_TYPE_ROBOT)
            
            if not self.robot.Valid():
                log.warning("RoboDK ist offen, aber es wurde kein Roboter in der Station gefunden!")
            else:
                log.info(f"RoboDK ERFOLGREICH verbunden. Aktiver Roboter: {self.robot.Name()}")
        except Exception as e:
            log.error(f"Konnte nicht mit RoboDK verbinden. Fehler: {e}")

    def ads_connect(self):
        log.info(f"Verbinde mit TwinCAT ({AMS_NET_ID}:{ADS_PORT}) ...")
        try:
            self.plc = pyads.Connection(AMS_NET_ID, ADS_PORT)
            self.plc.open()
            
            self._ads_write('bridge_running', True)
            self._ads_write('connected', True)
            self._ads_write('busy', False)
            self._ads_write('done', False)
            self._ads_write('error', False)
            self._ads_write('error_code', 0)
            self._ads_write('prog_line_ready', False)
            self._ads_write('prog_line_saved', False)
            
            self._ads_connected = True
            log.info("ADS-Verbindung ERFOLGREICH.")
            return True
        except Exception as e:
            log.error(f"ADS-Verbindung fehlgeschlagen: {e}")
            return False

    def ads_disconnect(self):
        if self.plc:
            try:
                self._ads_write('bridge_running', False)
                self._ads_write('connected', False)
                self.plc.close()
                log.info("ADS getrennt.")
            except:
                pass
            self.plc = None
            self._ads_connected = False

    # ----------------------------------------------------------
    # ---> GEFIXT: Thread-Safe ADS Wrapper <---
    # ----------------------------------------------------------
    def _ads_read(self, var_key):
        with self.ads_lock:
            return self.plc.read_by_name(ADS_VAR[var_key])

    def _ads_write(self, var_key, value):
        with self.ads_lock:
            self.plc.write_by_name(ADS_VAR[var_key], value)

    def _ads_read_string(self, var_key):
        with self.ads_lock:
            return self.plc.read_by_name(ADS_VAR[var_key], plc_datatype=pyads.PLCTYPE_STRING)

    def _ads_write_string(self, var_key, value):
        with self.ads_lock:
            self.plc.write_by_name(ADS_VAR[var_key], value, plc_datatype=pyads.PLCTYPE_STRING)

    # ----------------------------------------------------------
    def _execute_robodk_line(self, line):
        OFFSET_X = 800.0  
        OFFSET_Y = 0.0
        OFFSET_Z = 500.0  

        if not self.robot or not self.robot.Valid(): return

        parts = line.strip().split()
        if not parts: return
        cmd = parts[0].upper()

        try:
            if cmd == 'LA':  
                if len(parts) >= 7:
                    x = float(parts[1]) + OFFSET_X
                    y = float(parts[2]) + OFFSET_Y
                    z = float(parts[3]) + OFFSET_Z
                    target_pose = robomath.xyzrpw_2_pose([x, y, z, 180.0, 0.0, 0.0])
                    self.robot.MoveL(target_pose)
            elif cmd == 'VF': 
                if len(parts) >= 2:
                    feed_mm_sec = float(parts[1]) / 60.0  
                    self.robot.setSpeed(feed_mm_sec)
        except Exception as e:
            log.error(f"  [RoboDK] Bewegung VERWEIGERT! Fehler: {e}")

    # ----------------------------------------------------------
    #  Background-Thread (Puffer Sammler)
    # ----------------------------------------------------------
    def _prog_line_collector_thread_func(self):
        log.info("[Puffer-Thread] Gestartet.")
        while self.running:
            if not self._ads_connected:
                time.sleep(0.1)
                continue
            
            try:
                ready = self._ads_read('prog_line_ready')
                saved = self._ads_read('prog_line_saved')
                
                if ready and not saved:
                    line = self._ads_read_string('prog_line')
                    if line:
                        self._prog_line_buffer.append(line)
                    
                    self._ads_write_string('prog_line', '')
                    self._ads_write('prog_line_ready', False)
                    self._ads_write('prog_line_saved', True)
                    time.sleep(0.001)
                    
                elif not ready and not saved:
                    self._ads_write('prog_line_saved', True)
                    time.sleep(0.001)
                else:
                    time.sleep(0.001)
                    
            except Exception as e:
                # ---> NEU: Sichtbares Fehler-Logging <---
                log.error(f"[Puffer-Thread] ADS-Fehler: {e}")
                time.sleep(0.1)
                
        log.info("[Puffer-Thread] Beendet.")

    # ----------------------------------------------------------
    #  Background-Thread (RoboDK Motion Worker)
    # ----------------------------------------------------------
    def _motion_worker_func(self):
        log.info("[Motion-Thread] Gestartet.")
        while self.running:
            try:
                job_lines = self._motion_queue.get(timeout=0.5)
                
                log.info(f"  [Motion-Thread] Führe {len(job_lines)} Zeilen in RoboDK aus...")
                for line in job_lines:
                    if not self.running: break
                    self._execute_robodk_line(line)
                
                self._motion_queue.task_done()
                
                # ---> GEFIXT: Nur auf False setzen, wenn WIRKLICH alle Blöcke fertig sind <---
                if self._ads_connected and self._motion_queue.empty():
                    self._ads_write('prog_line_exec', False)
                    log.info("  [Motion-Thread] Alle Blöcke abgeschlossen. (prog_line_exec = False)")
                    
            except queue.Empty:
                continue
            except Exception as e:
                log.error(f"[Motion-Thread] Kritischer Fehler: {e}")
        
        log.info("[Motion-Thread] Beendet.")

    # ----------------------------------------------------------
    #  AUSWERTUNG DER SPS-BEFEHLE
    # ----------------------------------------------------------
    def execute_command(self, command, parameter):
        cmd = command.strip().upper()
        param = parameter.strip()
        
        log.info(f"► CMD IN : [{cmd}] Param: '{param}'")

        success = True
        result_msg = "OK"
        err_code = 0
        err_msg = ""

        try:
            if cmd == 'GEO_LINE' or cmd == 'GEO_LINE_NOWAIT':
                if not param: param = self._ads_read_string('geo_line_str')
                self._execute_robodk_line(param)
                result_msg = 'GeoCode ausgeführt'

            elif cmd == 'CLEAR_PROG_BUFFER':
                self._prog_line_buffer.clear()
                # Auch die Queue leeren, falls wir abbrechen
                while not self._motion_queue.empty():
                    self._motion_queue.get_nowait()
                    self._motion_queue.task_done()
                result_msg = 'Buffer geleert'

            elif cmd == 'RUN_PROG_BUFFER':
                if not self._prog_line_buffer:
                    result_msg = 'Buffer war leer'
                    # Nur zurücksetzen, wenn die Queue auch wirklich leer ist
                    if self._motion_queue.empty():
                        self._ads_write('prog_line_exec', False)
                else:
                    lines_to_run = list(self._prog_line_buffer)
                    self._prog_line_buffer.clear()
                    
                    self._motion_queue.put(lines_to_run)
                    result_msg = f'{len(lines_to_run)} Zeilen an Motion-Worker übergeben'

            elif cmd == 'GET_POSE':
                result_msg = '0.000 0.000 100.000 0.000 0.000 0.000' 

            elif not cmd:
                 success = False
                 err_code = 99
                 err_msg = "Leerer Befehl empfangen"
                 
            else:
                result_msg = f"Setup-Befehl '{cmd}' übersprungen"

        except Exception as e:
            success = False
            err_code = 100
            err_msg = f"Sim-Error: {e}"

        log.info(f"◄ CMD OUT: Success={success}, Result='{result_msg}'")
        return success, result_msg, err_code, err_msg

    def _write_result(self, success, result, error_code, error_msg):
        self._ads_write_string('result', result[:999])
        self._ads_write('error', not success)
        self._ads_write('error_code', error_code)
        self._ads_write_string('error_msg', error_msg[:254])
        if success:
            self._ads_write('command', '')
            self._ads_write('parameter','')
            self._ads_write('geo_line_str','')
            self._ads_write('geo_block_str','')
        self._ads_write('busy', False)
        
        self._ads_write('done', True)

    def run(self):
        log.info("=" * 50)
        log.info(f"  MotionBridge SIMULATOR V{_VERSION}")
        log.info("=" * 50)

        self.robodk_connect()

        while not self.ads_connect():
            if not self.running: return
            time.sleep(1)

        self.running = True
        
        self._prog_line_thread = threading.Thread(target=self._prog_line_collector_thread_func)
        self._prog_line_thread.start()
        
        self._motion_thread = threading.Thread(target=self._motion_worker_func)
        self._motion_thread.start()

        log.info("Middleware läuft. Warte auf TwinCAT-Befehle (CTRL+C zum Beenden)...")
        log.info("-" * 50)

        try:
            while self.running:
                if not self._ads_connected:
                    time.sleep(0.5)
                    continue

                try:
                    execute = self._ads_read('execute')
                    done = self._ads_read('done')
                except:
                    self._ads_connected = False
                    continue

                if execute and not done:
                    self._ads_write('execute', False)
                    self._ads_write('busy', True)
                    self._ads_write('error', False)

                    time.sleep(0.01) 

                    command = self._ads_read_string('command')
                    parameter = self._ads_read_string('parameter')

                    success, res, err_c, err_m = self.execute_command(command, parameter)
                    self._write_result(success, res, err_c, err_m)

        except KeyboardInterrupt:
            pass
        finally:
            self.running = False
            if self._prog_line_thread: self._prog_line_thread.join(timeout=1.0)
            if self._motion_thread: self._motion_thread.join(timeout=1.0)
            self.ads_disconnect()
            log.info("Simulator beendet.")

if __name__ == '__main__':
    sim = AdsRoboDKBridge()
    sim.run()