package com.example.finance.interceptor;

import com.example.finance.common.BusinessException;
import com.example.finance.common.enums.UserRole;
import com.example.finance.entity.User;
import com.example.finance.mapper.UserMapper;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
class AdminInterceptorTest {

  @Mock
  private UserMapper userMapper;

  @InjectMocks
  private AdminInterceptor interceptor;

  @Mock
  private HttpServletRequest request;

  @Mock
  private HttpServletResponse response;

  @Test
  void demotedUserIsDeniedEvenWhenJwtStillClaimsAdmin() throws Exception {
    when(request.getMethod()).thenReturn("GET");
    when(request.getAttribute("userId")).thenReturn(7L);
    when(request.getAttribute("role")).thenReturn(UserRole.ADMIN.getValue());
    User demoted = new User();
    demoted.setId(7L);
    demoted.setRole(UserRole.NORMAL.getValue());
    when(userMapper.selectById(7L)).thenReturn(demoted);

    BusinessException ex = assertThrows(BusinessException.class,
        () -> interceptor.preHandle(request, response, new Object()));

    assertEquals(6004, ex.getCode());
  }

  @Test
  void currentDatabaseAdminIsAllowedEvenWhenJwtRoleIsStale() throws Exception {
    when(request.getMethod()).thenReturn("GET");
    when(request.getAttribute("userId")).thenReturn(8L);
    when(request.getAttribute("role")).thenReturn(UserRole.NORMAL.getValue());
    User admin = new User();
    admin.setId(8L);
    admin.setRole(UserRole.ADMIN.getValue());
    when(userMapper.selectById(8L)).thenReturn(admin);

    assertTrue(interceptor.preHandle(request, response, new Object()));
  }

  @Test
  void deletedUserIsDenied() throws Exception {
    when(request.getMethod()).thenReturn("GET");
    when(request.getAttribute("userId")).thenReturn(9L);
    when(userMapper.selectById(9L)).thenReturn(null);

    BusinessException ex = assertThrows(BusinessException.class,
        () -> interceptor.preHandle(request, response, new Object()));

    assertEquals(6004, ex.getCode());
  }
}
