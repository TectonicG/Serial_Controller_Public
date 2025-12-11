import serial
import serial.tools.list_ports
from PyQt6.QtWidgets import QComboBox, QPushButton, QPlainTextEdit, QVBoxLayout, QHBoxLayout, QLineEdit, QLabel
from PyQt6.QtCore import QThread, pyqtSignal, QObject
from datetime import datetime
import queue

class SerialController(QObject):
    finished = pyqtSignal()

    def __init__(self, serial_connection=None):
        super().__init__()
        if serial_connection is not None:
            self.serial_connection = serial_connection
        self._stopping = False
        #Reader and writer objects
        self.serial_reader = SerialReader(serial_connection) 
        self.serial_writer = SerialWriter(serial_connection) 
        #Threads for each to live in
        self.reader_thread = QThread()
        self.writer_thread = QThread()
        #Move the workers to their own threads
        self.serial_reader.moveToThread(self.reader_thread)
        self.serial_writer.moveToThread(self.writer_thread)
        #Methods to start running in the thread
        self.reader_thread.started.connect(self.serial_reader.start_reading)
        self.writer_thread.started.connect(self.serial_writer.start_writer)
        #Clean exits
        self.serial_reader.finished.connect(self.reader_thread.quit)
        self.serial_reader.finished.connect(self.serial_reader.deleteLater)
        self.reader_thread.finished.connect(self.reader_thread.deleteLater)

        self.serial_writer.finished.connect(self.writer_thread.quit)
        self.serial_writer.finished.connect(self.serial_writer.deleteLater)
        self.writer_thread.finished.connect(self.writer_thread.deleteLater)

        #If either thread crashes, (Major serial errors) quit both
        self.serial_reader.finished.connect(self._on_any_worker_finished)
        self.serial_writer.finished.connect(self._on_any_worker_finished)
        

    def start(self):
        #If the thread is not already running, start it
        if not self.reader_thread.isRunning():
            self.reader_thread.start()
        if not self.writer_thread.isRunning():
            self.writer_thread.start()

    def stop(self):
        #We don't wanna run this over and over again from both threads when they are done
        if self._stopping:
            return
        self._stopping = True

        try:
            #Ask loops that they exit
            if self.serial_reader:
                self.serial_reader.stop()
            if self.serial_writer:
                self.serial_writer.stop()
            #If the threads are running, stop them
            if self.reader_thread.isRunning():
                self.reader_thread.quit()
                self.reader_thread.wait()
            if self.writer_thread.isRunning():       
                self.writer_thread.quit()
                self.writer_thread.wait()
        finally:
            #Let the main gui know the reader and writer have been stopped and rest the references
            self.finished.emit()
            self.serial_thread = None
            self.serial_reader = None
            self.writer_thread = None
            self.serial_writer = None
    
    def _on_any_worker_finished(self):
        self.stop()

    def is_a_serial_thread_running(self) -> bool:
        return (self.reader_thread and self.reader_thread.isRunning()) or ((self.writer_thread and self.writer_thread.isRunning()))

class SerialWriter(QObject):
    finished = pyqtSignal()
    def __init__(self, serial_connection):
        super().__init__()
        self.serial_connection = serial_connection
        self._running = True
        self.write_queue = queue.Queue()
        self._SENTINEL = object()  # unique token to shutdown the writer thread

    def queue_write(self, data):
        if isinstance(data, str):
            data = data.encode("utf-8", errors="replace")
        self.write_queue.put(data)

    def start_writer(self):
        try: 
            while self._running:
                try:
                    #See if there is something in the queue
                    payload = self.write_queue.get()
                    #Kill this thread if we get the sentinal obejct as the payload
                    if payload is self._SENTINEL or not self._running:
                        break
                #if not, skip the rest
                except queue.Empty:
                    continue
                #if for some reason there is nothing in the payload, skip the rest
                if not payload:
                    continue

                try:
                    self.serial_connection.write(payload)
                except serial.SerialTimeoutException:
                    print("Write timed out")
                #Get outa here if there was a serious serial error
                except serial.SerialException as e:
                    print(f"Write exception: {e}")
                    self._running = False
                    break
        finally:
            #Let QT know when we are done here
            self.finished.emit()
                
    def stop(self):
        self._running = False
        self.write_queue.put(self._SENTINEL)

class SerialReader(QObject):
    data_received = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(self, serial_connection):
        #Have to init the QObject I created and register signals and slots with QT
        super().__init__()
        self.serial_connection = serial_connection
        self._running = True

    #Read serial data from the com port as soon as it comes in
    def start_reading(self):
        import time
        try:
            while self._running:
                try:
                    #Returns nothing if there is a timeout
                    raw = self.serial_connection.readline()
                    if raw:
                        #Read until a newline, decode the raw bytes, and strip newlines, returns and whitespace
                        line = raw.decode(errors="replace").strip()
                        #Send the data out
                        self.data_received.emit(line)
                    else:
                        time.sleep(0.01)
                #Check for serious errors with the port
                except serial.SerialException as e:
                    print("Port Error")
                    self._running = False
                    break
                #Check for corrupted data or timeouts and delay before retry
                except Exception as e:
                    print(f"Read Error: {e}")
                    time.sleep(0.05)
        finally:
            #Tell QT it can kill this thread when it's ready
            self.finished.emit()        

    def stop(self):
        self._running = False

# RefreshingComboBox overrides QComboBox.showPopup().
# When the user opens the dropdown, Qt/PyQt calls com_port_dropdown.showPopup() on THIS instance.
# Because the instance is a RefreshingComboBox, our showPopup() runs first (override).
# We refresh the items, then call super().showPopup() to run QComboBox’s real popup code.
class RefreshingComboBox(QComboBox):
    def __init__(self, refresher, parent=None):
        super().__init__(parent)
        self.refreshing_box = refresher

    def showPopup(self):
        if callable(self.refreshing_box):
            self.refreshing_box()
        super().showPopup()

class SerialManager(QObject):
    data_received = pyqtSignal(str)
    data_sent = pyqtSignal(str)
    connected = pyqtSignal()
    finished = pyqtSignal()
    def __init__(self, layout, parent=None):
        #Have to init the QObject I created and register signals and slots with QT
        super().__init__(parent)
        #Give this class somewhere to put it's buttons and drop boxes
        self.layout = layout
        #Stores the serial conneciton object
        self.serial_connection = None
        #A placeholder for the serial controller
        self.serial_controller = None
        #Controls if a timestamp is added to the serial display box
        self.add_serial_data_timestamp = False
        #Flag to enable serial data to be showed
        self.show_incoming_data_flag = True
        #Setup the actual layout for this class
        self.setup_layout()
        self.set_connection_button_state()

    def setup_layout(self):
        layout = self.layout

        serial_controls_container_layout = QVBoxLayout()
        serial_communications_container = QHBoxLayout()
        incoming_serial_communications_container = QVBoxLayout()
        incoming_serial_terminal_option_buttons_layout = QHBoxLayout()
        outgoing_serial_commincation_control = QVBoxLayout()
        outgoing_serial_controls_layout = QHBoxLayout()
        outgoing_serial_communications_control_stack = QVBoxLayout()

        #Create a dropdown for the comports that are detected on the computer
        self.com_port_dropdown = RefreshingComboBox(self.refresh_com_ports)
        self.refresh_com_ports()
        serial_controls_container_layout.addWidget(self.com_port_dropdown)

        #Create a dropdown for supported baud rates
        self.baud_rate_dropdown = QComboBox()
        self.add_baud_rates_to_dropdown()
        serial_controls_container_layout.addWidget(self.baud_rate_dropdown)

        #Create a connection button
        self.connection_button = QPushButton("Connect")
        self.connection_button.clicked.connect(self.connect_to_com_port)
        serial_controls_container_layout.addWidget(self.connection_button)

        #Add the ability to timestamp the incoming messaged
        self.timestamp_button = QPushButton("Enable Timestamp")
        self.timestamp_button.clicked.connect(self.enable_timestamp_on_serial_data)
        serial_controls_container_layout.addWidget(self.timestamp_button)

    #Start RX 
        #Make a boc for the incoming serial data to be displayed in but don't add it to the layout yet        
        self.serial_data_display_box = QPlainTextEdit()
        self.serial_data_display_box.setReadOnly(True)
        self.serial_data_display_box.setMaximumBlockCount(5000)

        #Add a clear button for the incoming serial terminal
        self.clear_rx_button = QPushButton("Clear")
        self.clear_rx_button.clicked.connect(self.serial_data_display_box.clear)
        incoming_serial_terminal_option_buttons_layout.addWidget(self.clear_rx_button)

        #Add an autoscroll option to the text box
        jump_to_bottom_button = QPushButton("Autoscroll")
        jump_to_bottom_button.clicked.connect(self.jump_to_bottom_of_serial_viewer)
        incoming_serial_terminal_option_buttons_layout.addWidget(jump_to_bottom_button)

        #Add a show button to the incoming serial data display box
        self.show_serial_data_button = QPushButton("Hide Data")
        self.show_serial_data_button.clicked.connect(self.toggle_show_incoming_serial_data)
        incoming_serial_terminal_option_buttons_layout.addWidget(self.show_serial_data_button)

    #End RX
    #Start TX
        #Place to echo the command being sent
        self.outgoing_echo_box = QPlainTextEdit()
        self.outgoing_echo_box.setReadOnly(True)
        self.data_sent.connect(self.update_outgoing_message_box)
        #Place to input serial data to be sent
        self.outgoing_serial_message = QLineEdit()
        self.outgoing_serial_message.setPlaceholderText("Enter Serial Message")
        outgoing_serial_communications_control_stack.addWidget(self.outgoing_serial_message)
        #Add a clear button
        self.clear_tx_button = QPushButton("Clear")
        self.clear_tx_button.clicked.connect(self.outgoing_echo_box.clear)
        outgoing_serial_controls_layout.addWidget(self.clear_tx_button)
        #Add an endline option
        end_line_label = QLabel("Endline: ")
        outgoing_serial_controls_layout.addWidget(end_line_label)
        self.line_ending_control = QComboBox()
        self.setup_line_endings_combo_box(self.line_ending_control)
        outgoing_serial_controls_layout.addWidget(self.line_ending_control)
        #Add a send button
        self.send_message_button = QPushButton("Send Message")
        self.send_message_button.clicked.connect(self.send_outgoing_message_from_textbox)
        outgoing_serial_controls_layout.addWidget(self.send_message_button)
        #Add controls layout
        outgoing_serial_communications_control_stack.addLayout(outgoing_serial_controls_layout)
        outgoing_serial_commincation_control.addLayout(outgoing_serial_communications_control_stack)
        #Add the echo box to the sent messages
        outgoing_serial_commincation_control.addWidget(self.outgoing_echo_box)

    #End TX 

        #Add the buttons to the layout before the serial data disaply
        incoming_serial_communications_container.addLayout(incoming_serial_terminal_option_buttons_layout)
        incoming_serial_communications_container.addWidget(self.serial_data_display_box)

        serial_communications_container.addLayout(incoming_serial_communications_container)
        serial_communications_container.addLayout(outgoing_serial_commincation_control)
        serial_controls_container_layout.addLayout(serial_communications_container)

        layout.addLayout(serial_controls_container_layout)

    def visible(self, s: str) -> str:
        # Turn control characters into escaped sequences: "\n" -> "\\n", "\r" -> "\\r", etc.
        return s.encode("unicode_escape").decode("ascii")

    def send_serial_message(self, text):
        if not (self.serial_controller and self.is_serial_connected()):
            return False
        # send real bytes
        self.serial_controller.serial_writer.queue_write(text)

        timestamp = ""
        if(self.add_serial_data_timestamp):
                timestamp = datetime.now().strftime("%H:%M:%S.%f")[:-3] + " -> "

        self.data_sent.emit(timestamp + text)
        return True

    def send_outgoing_message_from_textbox(self):

        text = self.outgoing_serial_message.text()
        if not text:
            return False
        
        eol = self.line_ending_control.currentData() or ""
        payload = text + eol
        
        return self.send_serial_message(payload)  
    
    def update_outgoing_message_box(self, text):
        self.outgoing_echo_box.appendPlainText(text)

        self.outgoing_serial_message.setFocus()

    def setup_line_endings_combo_box(self, combo_box):
        supported_line_endings = [
            ("None", ""),
            ("Newline", "\n"),
            ("Return", "\r"),
            ("Return & Newline", "\r\n")
            ]
        combo_box.clear()
        for label, value in supported_line_endings:
            combo_box.addItem(label, value)
        combo_box.setCurrentIndex(0)

    def jump_to_bottom_of_serial_viewer(self):
        scroll_bar = self.serial_data_display_box.verticalScrollBar()
        scroll_bar.setValue(scroll_bar.maximum())

    def enable_timestamp_on_serial_data(self):
        self.add_serial_data_timestamp = not self.add_serial_data_timestamp
        if self.add_serial_data_timestamp:
            self.timestamp_button.setText("Disable Timestamp")
        else:
            self.timestamp_button.setText("Enable Timestamp")

    def toggle_show_incoming_serial_data(self):
        self.show_incoming_data_flag = not self.show_incoming_data_flag
        if self.show_incoming_data_flag:
            self.show_serial_data_button.setText("Hide Data")
        else:
            self.show_serial_data_button.setText("Show Data")

    def update_incoming_serial_data_display(self, data:str):
        if not self.show_incoming_data_flag:
            return
        timestamp = ""
        if(self.add_serial_data_timestamp):
                timestamp = datetime.now().strftime("%H:%M:%S.%f")[:-3] + " -> "
        self.serial_data_display_box.appendPlainText(timestamp + data)


    #Creates a list of avaliable com ports for the program to connect to 
    def refresh_com_ports(self):
        self.com_port_dropdown.clear()
        ports = serial.tools.list_ports.comports()
        for port in ports:
                self.com_port_dropdown.addItem(port.device)
        
    #Lists buad rates, not sure if all of these are supported here acutally
    def add_baud_rates_to_dropdown(self):
        supported_baud_rates = [300, 600, 750, 1200, 2400, 4800, 9600, 19200, 31250, 38400, 57600, 74880, 115200, 230400, 250000, 460800, 500000, 921600, 1000000, 2000000]
        for baud in supported_baud_rates:
            self.baud_rate_dropdown.addItem(str(baud))
        self.baud_rate_dropdown.setCurrentText('115200')

    #Connects to a com port and starts a thread to recieve serial data in the backgorund
    def connect_to_com_port(self):
        #Check to see if either the read or wrie threads are running
        if self.serial_controller and self.serial_controller.is_a_serial_thread_running():
            print("Thread is still running. Please disconnect first.")
            return
        com_port = self.com_port_dropdown.currentText()
        baud = int(self.baud_rate_dropdown.currentText())
        if not self.is_serial_connected():
            try:
                self.serial_connection = serial.Serial(com_port, baud, timeout=0.1, write_timeout=0.2)
                print(f"Connection to {com_port} sucessful")
                self.connected.emit()
                self.set_connection_button_state()

                self.serial_controller = SerialController(self.serial_connection)

                self.serial_controller.serial_reader.data_received.connect(self.data_received.emit)
                self.serial_controller.serial_reader.data_received.connect(self.update_incoming_serial_data_display)

                self.serial_controller.finished.connect(self.on_controller_finished)

                self.serial_controller.start()
            except Exception as e:
                print(f"Could not connect to {com_port} at {baud}")
                print(f"Exception: {e}")
                self.set_connection_button_state()
        else:
            print(f"Serial connection has already been established on {com_port}")

    #Dissconnects from a com port and kills the serial recieve thread
    def disconnect_from_com_port(self):
        if self.serial_controller:
            #Really not a big deal but this doesnt need to run if the user hits disconnect
            try:
                self.serial_controller.finished.disconnect(self.on_controller_finished)
            except (TypeError, RuntimeError):
                pass
            self.serial_controller.stop()
            self.serial_controller = None

        try:
            if self.is_serial_connected():
                    self.serial_connection.close()
                    self.finished.emit()
                    print("Serial Connection Closed")
        except serial.SerialException as e:
            print(f"Error closing port: {e}")
        finally:
            self.serial_connection = None
            self.set_connection_button_state()

    #If there is a serious error with the worker reading from the serial port
    #Make sure that the serial connection is closed and the button state is set to reflect
    def on_controller_finished(self):
        if self.is_serial_connected():
            try:
                self.serial_connection.close()
                print("Serial connection closed")
            except Exception as e:
                print(f"Error closing port {e}")
        self.serial_controller = None
        self.set_connection_button_state()
        self.finished.emit()

    #Sets the conneciton button state and function based on the serial connection state
    def set_connection_button_state(self):
        connected = self.is_serial_connected()
        #Disconnect all signals from the button (safe)
        self.connection_button.clicked.disconnect()
        if connected:
            self.connection_button.clicked.connect(self.disconnect_from_com_port)
            self.connection_button.setText("Disconnect")
        else:
            self.connection_button.clicked.connect(self.connect_to_com_port)
            self.connection_button.setText("Connect")

        
        self.com_port_dropdown.setEnabled(not connected)
        self.baud_rate_dropdown.setEnabled(not connected)
        self.outgoing_serial_message.setEnabled(connected)
        self.send_message_button.setEnabled(connected)

    #Checks to see if there is a serial object and there is a serial conneciton
    def is_serial_connected(self) -> bool:
        sc = self.serial_connection
        #see if there is a serial connection and then see if there an is_open attribute and return the value
        #A True means we are connected and there is an attribute is_open
        return bool(sc and getattr(sc, "is_open", False))


    