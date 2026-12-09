"""Limpieza y pausas de navegación sin perder resultados ni salidas de scripts."""

from contextlib import redirect_stdout
import io
import os
import unittest
from unittest.mock import patch

import initialize
from ui import console_formatting, database_viewer


class ConsoleNavigationTests(unittest.TestCase):
    def test_redirected_output_is_not_cleared_or_paused(self):
        output = io.StringIO()
        with redirect_stdout(output), patch('builtins.input', side_effect=AssertionError('No debe pausar un script')), patch.object(
            console_formatting.os, 'system'
        ) as shell:
            console_formatting.clear_screen()
            console_formatting.pause_screen()
        shell.assert_not_called()
        self.assertEqual(output.getvalue(), '')

    def test_interactive_windows_uses_cls(self):
        with patch.object(console_formatting, 'is_interactive', return_value=True), patch.object(
            console_formatting.os, 'name', 'nt'
        ), patch.object(console_formatting.os, 'system', return_value=0) as shell:
            console_formatting.clear_screen()
        shell.assert_called_once_with('cls')

    def test_interactive_result_pause_waits_for_enter(self):
        with patch.object(console_formatting, 'is_interactive', return_value=True), patch('builtins.input', return_value='') as read:
            console_formatting.pause_screen()
        read.assert_called_once()

    def test_pagination_clears_each_page_and_uses_available_height(self):
        output = io.StringIO()
        with redirect_stdout(output), patch.object(database_viewer, 'clear_screen') as clear, patch.object(
            database_viewer.shutil, 'get_terminal_size', return_value=os.terminal_size((100, 60))
        ), patch('builtins.input', return_value='') as read:
            result = database_viewer._print_paginated('\n'.join(f'row-{number}' for number in range(60)))
        self.assertTrue(result)
        self.assertEqual(clear.call_count, 2)
        self.assertEqual(read.call_count, 1)
        self.assertIn('row-53', output.getvalue())
        self.assertIn('row-59', output.getvalue())

    def test_main_preserves_a_result_until_pause_before_redrawing_menu(self):
        events = []
        output = io.StringIO()
        with redirect_stdout(output), patch.object(initialize, 'load_dataset_root', return_value=None), patch.object(
            initialize, 'clear_screen', side_effect=lambda: events.append('clear')
        ), patch.object(initialize, 'pause_screen', side_effect=lambda: events.append('pause')), patch.object(
            initialize, 'initialize_database', side_effect=lambda: events.append('result')
        ), patch('builtins.input', side_effect=['1', '0']):
            initialize.main()
        position = events.index('result')
        self.assertEqual(events[position:position + 3], ['result', 'pause', 'clear'])

    def test_main_preserves_errors_until_acknowledged(self):
        output = io.StringIO()
        with redirect_stdout(output), patch.object(initialize, 'load_dataset_root', return_value=None), patch.object(
            initialize, 'clear_screen'
        ), patch.object(initialize, 'pause_screen') as pause, patch.object(
            initialize, 'show_table_menu', side_effect=ValueError('simulated navigation error')
        ), patch('builtins.input', side_effect=['7', '0']):
            initialize.main()
        self.assertIn('simulated navigation error', output.getvalue())
        pause.assert_called_once()


if __name__ == '__main__':
    unittest.main()
