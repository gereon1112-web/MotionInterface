#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
ADS-HexaBridge SIMULATOR (Trockenlauf)
Simuliert die Kommunikation zwischen TwinCAT und der HexaBOF ohne Hardware.
Autor: KI-Assistenz
"""

import pyads
import time
import sys
import logging
import signal
import traceback
import threading

# ============================================================
# Konfiguration
# ============================================================
_VERSION = "SIM-1.20"

# --- ADS-Konfiguration ---
# AMS_NET_ID = '172.16.4.140.1.1'  # anpassen: Twincat - Doppelklick auf System
AMS_NET_ID = '127.0.0.1.1.1'
ADS_PORT = 851

# --- ADS-Variablennamen ---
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

# --- Logging ---
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%H:%M:%S',
    handlers=[logging.StreamHandler(sys.stdout)]
)
log = logging.getLogger('HexaSim')

# ============================================================
# Simulator-Klasse
# ============================================================
class AdsHexaBridgeSimulator:
    def __init__(self):
        self.plc = None
        self.running = False
        self._ads_connected = False
        
        self._prog_line_thread = None
        self._prog_line_stop = False
        self._prog_line_pause = False
        self._prog_line_buffer = []

        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

    def _signal_handler(self, signum, frame):
        log.info("\n>>> Beenden angefordert (CTRL+C) <<<")
        self.running = False

    # ----------------------------------------------------------
    #  ADS-Verbindung
    # ----------------------------------------------------------
    def ads_connect(self):
        log.info(f"Verbinde mit TwinCAT ({AMS_NET_ID}:{ADS_PORT}) ...")
        try:
            self.plc = pyads.Connection(AMS_NET_ID, ADS_PORT)
            self.plc.open()
            
            # Initiale Simulation-Zustände setzen
            self._ads_write('bridge_running', True)
            self._ads_write('connected', True)  # Simuliere direkte HexaBOF-Verbindung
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

    def _ads_read(self, var_key):
        return self.plc.read_by_name(ADS_VAR[var_key])

    def _ads_write(self, var_key, value):
        self.plc.write_by_name(ADS_VAR[var_key], value)

    def _ads_read_string(self, var_key):
        return self.plc.read_by_name(ADS_VAR[var_key], plc_datatype=pyads.PLCTYPE_STRING)

    def _ads_write_string(self, var_key, value):
        self.plc.write_by_name(ADS_VAR[var_key], value, plc_datatype=pyads.PLCTYPE_STRING)

    # ----------------------------------------------------------
    #  Background-Thread (Puffer)
    # ----------------------------------------------------------
    def _prog_line_collector_thread_func(self):
        log.info("[Puffer-Thread] Gestartet.")
        while not self._prog_line_stop and self.running:
            if not self._ads_connected or self._prog_line_pause:
                time.sleep(0.1)
                continue
            
            try:
                if self._ads_read('prog_line_exec'):
                    time.sleep(0.1)
                    continue

                ready = self._ads_read('prog_line_ready')
                saved = self._ads_read('prog_line_saved')
                
                if ready and not saved:
                    line = self._ads_read_string('prog_line')
                    if line:
                        self._prog_line_buffer.append(line)
                        log.info(f"  [Puffer] Gespeichert: '{line}' (Total: {len(self._prog_line_buffer)})")
                    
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
                log.debug(f"[Puffer-Thread] ADS-Lese-Fehler: {e}")
                time.sleep(0.1)
                
        log.info("[Puffer-Thread] Beendet.")

    # ----------------------------------------------------------
    #  SIMULATION DER BEFEHLE
    # ----------------------------------------------------------
    def execute_command(self, command, parameter):
        """Simuliert die Befehlsausführung der echten HexaBridge"""
        cmd = command.strip().upper()
        param = parameter.strip()
        
        log.info(f"► CMD IN : [{cmd}] Param: '{param}'")
        
        # Simuliere eine kleine Verarbeitungszeit
        time.sleep(0.1)

        success = True
        result_msg = "OK_SIMULATED"
        err_code = 0
        err_msg = ""

        try:
            if cmd == 'PING':
                result_msg = 'PONG'
            
            elif cmd == 'GEO_LINE':
                if not param: param = self._ads_read_string('geo_line_str')
                log.info(f"  [Sim] Führe GeoLine aus: '{param}'")
                time.sleep(0.2) # Bewegung simulieren
                result_msg = 'GeoCode SIM ausgeführt'

            elif cmd == 'GEO_LINE_NOWAIT':
                if not param: param = self._ads_read_string('geo_line_str')
                result_msg = 'GeoCode SIM gesendet'

            elif cmd == 'CLEAR_PROG_BUFFER':
                self._prog_line_buffer.clear()
                result_msg = 'Buffer geleert'

            elif cmd == 'RUN_PROG_BUFFER':
                if not self._prog_line_buffer:
                    result_msg = 'Buffer war leer'
                else:
                    self._prog_line_pause = True
                    lines_to_run = len(self._prog_line_buffer)
                    log.info(f"  [Sim] Führe {lines_to_run} gepufferte Zeilen aus...")
                    
                    # Simuliere Ausführungszeit (0.1s pro Zeile)
                    time.sleep(lines_to_run * 0.1)
                    
                    self._prog_line_buffer.clear()
                    self._ads_write('prog_line_exec', False)
                    self._prog_line_pause = False
                    result_msg = f'{lines_to_run} Zeilen SIM ausgeführt'

            elif cmd == 'GET_POSE':
                result_msg = '0.000 0.000 100.000 0.000 0.000 0.000' # Simuliere Home-Pos

            elif cmd in ['SET_KS', 'SET_FEED', 'SET_SPEED_AXIS']:
                result_msg = f'Einstellung [{cmd}] simuliert'

            elif cmd in ['LINE_ABS', 'MOVE_TO']:
                log.info(f"  [Sim] Fahre zu: {param}")
                time.sleep(0.5)
                result_msg = 'Bewegung SIM abgeschlossen'

            elif not cmd:
                 success = False
                 err_code = 99
                 err_msg = "Leerer Befehl empfangen"
                 
            else:
                # Auffangbecken für alle anderen Befehle
                result_msg = f"Befehl '{cmd}' simuliert"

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
        
        # Done-Flanke erzeugen
        self._ads_write('done', True)

    # ----------------------------------------------------------
    #  Main Loop
    # ----------------------------------------------------------
    def run(self):
        log.info("=" * 50)
        log.info(f"  HexaBridge SIMULATOR V{_VERSION}")
        log.info("=" * 50)

        while not self.ads_connect():
            if not self.running: return
            time.sleep(1)

        self.running = True
        
        self._prog_line_thread = threading.Thread(target=self._prog_line_collector_thread_func)
        self._prog_line_thread.start()

        log.info("Simulator läuft. Warte auf SPS-Befehle (CTRL+C zum Beenden)...")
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

                # Steigende Flanke von bExecute erkennen
                if execute and not done:
                    # 1. Sofortiges Feedback an TwinCAT: "Ich habe den Befehl, ich arbeite!"
                    self._ads_write('execute', False)
                    self._ads_write('busy', True)
                    self._ads_write('error', False)

                    # WICHTIG: TwinCAT Zeit geben (SPS-Zyklen), um den Busy-Status zu lesen!
                    time.sleep(0.3) 

                    # 2. Strings auslesen
                    command = self._ads_read_string('command')
                    parameter = self._ads_read_string('parameter')

                    # 3. Befehl simulieren
                    success, res, err_c, err_m = self.execute_command(command, parameter)
                    
                    # 4. Ergebnis melden (Done = True)
                    self._write_result(success, res, err_c, err_m)

        except KeyboardInterrupt:
            pass
        finally:
            self.running = False
            if self._prog_line_thread:
                self._prog_line_thread.join(timeout=1.0)
            self.ads_disconnect()
            log.info("Simulator beendet.")

if __name__ == '__main__':
    sim = AdsHexaBridgeSimulator()
    sim.run()