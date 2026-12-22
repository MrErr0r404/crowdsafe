# Demo script

Run `python run.py` and choose **Supervisor**. Use 5× speed between steps. Pause before you read a plan: it expires after 60 s of run time.

1. **Venue editor.** Show Demo Ground, its scale and "Ready to simulate". To show calibration, make a new venue, upload `samples/venues/demo-ground.svg`, choose "Set scale" and click both ends of the top edge (160 m).
2. **Safety audit.** Run it for 5,000 people. Exit A is the most critical: losing it adds about 2 minutes.
3. **Compare.** Start "Blocked exit" with 10 seeds now, so it finishes in the background.
4. **Live operations.** Open "Peak egress" (seed 42) and press Start. Approve the first plan.
5. At about 0:30, choose **Report incident, Exit blocked, Exit A**. That is three clicks.
6. Press Pause. Show the alert, its reasons and the new plan. Open "What changes".
7. Choose **Test first** and run the comparison. Point out any row where "Do nothing" is better.
8. Approve the plan. Show the new routes in bold, the old ones faded, and the Messages tab.
9. Resume at 5×. Click a zone to show its trend and forecast.
10. Open **Compare** and read the results, including where the baseline wins.
11. **Replay and report.** Open the run, drag to 0:30 and download the PDF.

**Backup:** "Replay and report" always has a prerecorded "Blocked exit" run. It is a real engine run whose plans were approved automatically, and it is labelled so.
