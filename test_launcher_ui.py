import unittest
from launcher_ui import default_output,input_safe,friendly_error


class MenuPolicyTests(unittest.TestCase):
    def setUp(self):
        self.outputs=[dict(card='/dev/dri/card0',connector='DSI-2'),dict(card='/dev/dri/card0',connector='DSI-1')]
    def test_primary_output_is_preselected(self):
        self.assertEqual(default_output(self.outputs),1)
    def test_secondary_never_sends_input_to_primary(self):
        self.assertFalse(input_safe(self.outputs,self.outputs[0]))
        self.assertTrue(input_safe(self.outputs,self.outputs[1]))
    def test_single_hdmi_can_be_controlled(self):
        output=dict(card='/dev/dri/card1',connector='HDMI-A-1')
        self.assertTrue(input_safe([output],output))
    def test_multiple_cards_do_not_guess_input_mapping(self):
        other=dict(card='/dev/dri/card1',connector='DP-1')
        self.assertFalse(input_safe(self.outputs+[other],self.outputs[1]))
    def test_actionable_usb_authorization_message(self):
        self.assertIn('ADB 授權',friendly_error('board unauthorized'))


if __name__=='__main__':unittest.main()
