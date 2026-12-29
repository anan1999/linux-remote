import unittest
from drm_capture import CapturePacer


class CapturePolicyTests(unittest.TestCase):
    def test_idle_polling_returns_to_requested_rate_on_motion(self):
        pacer=CapturePacer()
        self.assertEqual(pacer.interval(60,idle_seconds=3),.2)
        self.assertEqual(pacer.interval(60,idle_seconds=0),1/60)

    def test_heavy_capture_yields_cpu_to_the_app(self):
        pacer=CapturePacer();pacer.observe(.03,.032)
        self.assertGreaterEqual(pacer.interval(60),.03/.55)

    def test_requested_rate_is_a_ceiling(self):
        pacer=CapturePacer();pacer.observe(.001,.002)
        self.assertEqual(pacer.interval(30),1/30)

    def test_thermal_reduction_precedes_emergency_pause(self):
        pacer=CapturePacer()
        self.assertEqual(pacer.interval(60,75000),1/15)
        self.assertEqual(pacer.interval(60,80000),1/8)


if __name__=='__main__':unittest.main()
